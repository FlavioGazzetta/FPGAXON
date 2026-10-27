#!/usr/bin/env python3
"""End-to-end software model: task -> motor cortex -> electrodes -> AFE ->
chip (bit-exact) -> uplink -> decoder.

Outputs (in --out, default ../out):
  samples.hex         ADC codes for the RTL testbench (first --rtl-seconds)
  dataset.npz         codes, ground truth, reference events
  summary.json        configs, detection statistics, bandwidth, decoding R^2
  blender_data.json   geometry + activity for blender/build_scene.py
  plots/*.png
"""
import argparse
import json
import os
import sys
import time

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from fpgaxon_sim import afe, dsp_ref, evaluate, network, packets, power, task as task_mod  # noqa: E402
from fpgaxon_sim import extracellular, sorting  # noqa: E402
from fpgaxon_sim.config import ChipConfig, SimConfig, to_dict  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--duration", type=float, default=60.0)
    ap.add_argument("--rtl-seconds", type=float, default=1.5)
    ap.add_argument("--anim-seconds", type=float, default=2.0)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--out", default=os.path.join(os.path.dirname(__file__), "..", "out"))
    ap.add_argument("--no-plots", action="store_true")
    ap.add_argument("--months", type=float, default=0.0, help="implant age: amplitude decline")
    ap.add_argument("--dead", default="", help="comma-separated dead electrodes, e.g. 3,7")
    ap.add_argument("--cols", type=int, default=4, help="array columns (4 rows): 4 -> 16 ch, 8 -> 32 ch")
    args = ap.parse_args()

    sim = SimConfig(duration_s=args.duration, seed=args.seed, implant_months=args.months, cols=args.cols,
                    dead_channels=tuple(int(c) for c in args.dead.split(",") if c))
    chip = ChipConfig(n_ch=sim.rows * sim.cols)
    out = os.path.abspath(args.out)
    os.makedirs(out, exist_ok=True)
    rng = np.random.default_rng(sim.seed)
    T0 = time.time()

    def log(msg):
        print(f"[{time.time() - T0:6.1f}s] {msg}", flush=True)

    tk = task_mod.center_out(sim.duration_s, sim.dt_ms * 1e-3, rng)
    pop = network.build_population(sim, rng)
    log(f"population: {len(pop['pos'])} neurons ({pop['exc'].sum()} exc) around {len(pop['sites'])} sites")
    st, sn, beta = network.simulate(pop, tk, sim, rng)
    log(f"network: {len(st)} spikes, mean rate {len(st) / len(pop['pos']) / sim.duration_s:.1f} Hz")

    ext = extracellular.synthesize(pop, st, sn, beta, tk, sim, chip.fs, rng)
    log(f"tissue: hash {ext['hash_rms_uv']:.1f} uV rms (>300 Hz), thermal+amp "
        f"{ext['thermal_uv'].mean():.1f} uV rms, {len(ext['artifact_samp'])} motion artifacts")
    codes, clipped = afe.digitize(afe.frontend(ext["total_uv"], sim, chip.fs), sim)
    log(f"AFE: {codes.shape[0]} ch x {codes.shape[1]} samples, clipped {clipped * 100:.3f}%")

    events, lfp, dbg = dsp_ref.run(codes, chip)
    log(f"chip model: {len(events)} spike events, {len(lfp)} LFP frames")

    n_rtl = int(args.rtl_seconds * chip.fs)
    afe.write_hex(codes[:, :n_rtl], os.path.join(out, "samples.hex"))
    log(f"wrote samples.hex ({n_rtl} frames) for the RTL testbench")

    stats = evaluate.detection_stats(events, ext, dbg["thr"], chip, sim, codes.shape[1])
    dec = evaluate.decode_velocity(events, lfp, tk, chip, sbp_frames=dbg["sbp"])

    raw_bps = chip.n_ch * chip.fs * sim.adc_bits
    pb = packets.packet_bytes(chip.n_ch)
    up_bytes = len(events) * pb["spike"] + len(lfp) * pb["lfp"] + len(dbg["sbp"]) * pb["sbp"]
    up_bps = up_bytes * 8 / sim.duration_s
    spk_bps = len(events) * pb["spike"] * 8 / sim.duration_s
    summary = dict(
        config=to_dict(sim, chip),
        n_neurons=int(len(pop["pos"])), n_spikes=int(len(st)),
        n_events=int(len(events)), n_lfp_frames=len(lfp),
        detection=stats,
        mean_sensitivity=float(np.nanmean([r["sensitivity"] for r in stats])),
        mean_fp_hz=float(np.mean([r["fp_hz"] for r in stats])),
        bandwidth=dict(raw_bps=raw_bps, uplink_bps=up_bps, spike_only_bps=spk_bps,
                       reduction=raw_bps / up_bps),
        decoding={k: {kk: vv for kk, vv in v.items() if kk not in ("pred", "model")}
                  for k, v in dec.items() if isinstance(v, dict)},
    )
    feats = evaluate.feature_stats(events, ext, pop["exc"], chip)
    summary["waveform_features"] = feats
    srt = evaluate.onchip_sorting(events, ext, chip)
    cents = srt.pop("centroids")
    summary["onchip_sorting"] = srt
    pw = power.budget(n_ch=chip.n_ch, fs=chip.fs, f_hi_khz=sim.afe_fh_hz / 1000, uplink_bps=up_bps)
    summary["power"] = {k: v for k, v in pw.items() if k != "rows"}
    summary["power"]["rows"] = [(n, mw) for n, mw, _ in pw["rows"]]
    curve = evaluate.channel_curve(dbg["sbp"], tk, chip)
    summary["decoding_vs_channels"] = {str(k): v for k, v in curve.items()}
    sa = evaluate.sens_by_amplitude(stats)
    summary["sensitivity_by_amplitude"] = {f">={a}uV": v for a, v in sa.items()}
    with open(os.path.join(out, "summary.json"), "w") as f:
        json.dump(summary, f, indent=1)
    np.savez_compressed(os.path.join(out, "dataset.npz"), codes=codes, events=events,
                        spk_samp=ext["spk_samp"], spk_nid=ext["spk_nid"], amp=ext["amp"],
                        pos=pop["pos"], exc=pop["exc"], sites=pop["sites"], vel=tk["vel"])

    # Kalman model on SBP for the live host receiver (host/receiver.py)
    km = dec["kalman:sbp"]["model"]
    np.savez(os.path.join(out, "decoder.npz"), feature="sbp", n_ch=chip.n_ch,
             sbp_fs=chip.fs / chip.sbp_dec, **km)

    export_blender(os.path.join(out, "blender_data.json"), pop, st, sn, events, tk, sim, chip,
                   ext["amp"], args.anim_seconds, sorting.assign(events, cents))

    print()
    print("ch  thr[uV]  units  sens   FP[Hz]  events[Hz]")
    for r in stats:
        print(f"{r['ch']:2d}  {r['thr_uv']:6.1f}  {r['n_det_units']:5d}  {r['sensitivity']:.2f}  "
              f"{r['fp_hz']:6.2f}  {r['event_hz']:7.1f}")
    print(f"\nmean sensitivity {summary['mean_sensitivity']:.3f}   mean FP {summary['mean_fp_hz']:.2f} Hz/ch")
    print(f"bandwidth: raw {raw_bps / 1e6:.2f} Mbit/s -> uplink {up_bps / 1e3:.1f} kbit/s "
          f"(x{raw_bps / up_bps:.0f} reduction; spikes alone {spk_bps / 1e3:.1f} kbit/s)")
    print("sensitivity by unit amplitude: " + "  ".join(f">={a} uV {v:.3f}" for a, v in sa.items()))
    for k in [k for k in dec if isinstance(dec[k], dict)]:
        print(f"decode velocity from {k:22s}: R2 vx={dec[k]['r2_vx']:.2f} vy={dec[k]['r2_vy']:.2f}")

    print(f"waveform features: {feats['labelled']} of {feats['n_events']} events labelled; trough-to-peak "
          f"width median {feats['width_rs_median']:.0f} samples (RS, n={feats['n_rs']}) vs "
          f"{feats['width_fs_median']:.0f} (FS, n={feats['n_fs']}); cell type from width "
          f"{feats['celltype_balanced_acc'] * 100:.0f}% (balanced); k-means sorting purity "
          f"{feats['sorting_purity'] * 100:.0f}%")
    print(f"on-chip sorting (centroids learned on the first 30 s, applied to the last 30 s): purity "
          f"{srt['purity'] * 100:.0f}% vs {srt['purity_unsorted'] * 100:.0f}% unsorted, "
          f"{srt['n_centroids']} centroids, {srt['sorted_frac'] * 100:.0f}% of events sorted")
    print("power budget:\n" + power.report(pw))
    print("Kalman R2 (SBP) vs channels: " + "  ".join(f"{k}:{m:.2f}" for k, (m, sd) in curve.items()))

    if not args.no_plots:
        import plots
        plots.make_all(out, codes, dbg, events, ext, tk, dec, chip, sim)
        log("plots written to out/plots/")


def export_blender(path, pop, st, sn, events, tk, sim, chip, amp, anim_s, units):
    m = st < anim_s
    sel = events[:, 0] < anim_s * chip.fs
    e, u = events[sel], units[sel]
    dt = tk["t"][1] - tk["t"][0]
    step = int(round(1 / 60 / dt))
    data = dict(
        units="micrometres, array frame: x/y on cortical surface, z = depth below pia",
        array=dict(rows=sim.rows, cols=sim.cols, pitch_um=sim.pitch_um,
                   shank_len_um=sim.shank_len_um, tip_depth_um=sim.tip_depth_um),
        sites=pop["sites"].round(1).tolist(),
        neurons=[dict(p=pop["pos"][i].round(1).tolist(), exc=bool(pop["exc"][i]),
                      home=int(pop["home"][i]), amp_uv=float(amp[pop["home"][i], i].round(1)))
                 for i in range(len(pop["pos"]))],
        anim_seconds=anim_s,
        spikes=dict(t=st[m].round(5).tolist(), n=sn[m].astype(int).tolist()),
        chip_events=dict(t=(e[:, 0] / chip.fs).round(5).tolist(), ch=e[:, 1].astype(int).tolist(),
                         peak=e[:, 2].astype(int).tolist(), unit=u.astype(int).tolist()),
        hand=dict(fps=60, vel=tk["vel"][::step][: int(anim_s * 60)].round(4).tolist()),
    )
    with open(path, "w") as f:
        json.dump(data, f)


if __name__ == "__main__":
    main()
