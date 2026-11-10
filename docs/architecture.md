# FPGAXON architecture

## System

```
            ┌───────────────────────────── implant ──────────────────────────────┐
 electrodes │  RHD2216 AFE ──SPI──►  FPGA (iCE40 UP5K)                ──UART──► radio │ ──► host
 4x4 array  │  amp + ADC            afe_spi_master ► fpgaxon_core ► uart_tx      (BLE,   │     receiver +
            │  20 kS/s/ch           (CAR, DSP, FIFO, buffers, packetizer, COBS)  planned)│     decoder
            └─────────────────────────────────────────────────────────────────────────┘
```

`fpgaxon_core` is synthesizable SystemVerilog with no vendor primitives. Only `fpgaxon_top.sv` and the pin file are board specific. Every state array is a synchronous-read RAM, which maps to block RAM on the FPGA and to SRAM macros on an ASIC.

## Front-end interface (`rtl/afe/afe_spi_master.sv`)

Speaks the Intan RHD2000 protocol (datasheet facts in [literature.md](literature.md)): SPI mode 0, 16-bit words, CS high for at least 154 ns between words. Each command's result comes back **two** commands later.

After reset the master runs the power-up program:

1. Two `READ(63)` commands.
2. `WRITE` registers 0–17:
   - two's-complement output, DSP offset removal at about 1.6 Hz
   - bandwidth 1 Hz–7.5 kHz
   - ADC and MUX bias for 320 kS/s
   - all amplifiers powered
3. Wait at least 100 µs.
4. `CALIBRATE`, then 9 dummy commands.
5. `READ(40..44)`, which must return "INTAN" (`id_ok`), and register 63 gives the chip ID.

It then sends one `CONVERT(0..15)` burst per frame tick (or an impedance-test frame, see below). Each received word is tagged with the command that produced it, so channels 14 and 15 of one frame arrive at the start of the next without being mislabelled. One transaction is 37 clocks, so a 16-channel scan is 592 of the 600 clocks per frame at 12 MHz.

With `CH_BASE` set, the scan converts amplifiers `CH_BASE` .. `CH_BASE + N_CH - 1` and powers only those (registers 14 to 17). The implant board uses this: it has an RHD2132 (32 unipolar amplifiers, one shared reference) with the 16 electrodes on amplifiers 8 to 23, whose pins face the lead (`CH_BASE = 8`, `make synth_implant` with `syn/implant.pcf`, see [hardware/implant](../hardware/implant)). `make spi` tests both settings.

## Recording core

### Common-average reference (`rtl/dsp/car.sv`)

Collects a frame of 16 samples in one bank while the previous frame is read out of the other. It subtracts `sum >>> 4` from each sample, with saturation. This removes noise and artifacts common to all channels (reference electrode, EMG, cable movement; Ludwig et al. 2009). The cost is one frame of latency and a 32-word RAM. `car_en` = 0 passes samples through with the same latency.

### Datapath (`rtl/dsp/spike_dsp.sv`)

One shared datapath serves all channels. Per-channel state (198 bits) is held in a 16-entry RAM. Each sample takes 6 clock cycles: accept, read state, two filter stages, a compare stage that registers every comparison, and the detect stage with write-back.

Per sample `x` (16-bit signed):

| Stage | Operation | Parameter | Meaning |
|---|---|---|---|
| High-pass 1 | `y1 = y1 - (y1>>>4) + x - x_prev` | K_HP = 4 | first order, about 205 Hz |
| High-pass 2 | same on `sat16(y1)` | K_HP = 4 | second order overall: spike band `hp` |
| LFP | `lp = lp + x - (lp>>>6)`, output `lp>>>6` | K_LP = 6 | about 50 Hz low-pass, decimated 40x to 500 Hz |
| Noise | `nm += step` if `16·abs(hp) > nm`, else `nm -= step`, with `step = max(1, nm>>8)` | K_N = 8 | running median of abs(hp) in Q4, about 13 ms time constant |
| Threshold | `thr = (nm * thr_mult) >> 8` | thr_mult = 107 | 6.69 x median = 4.5σ, since σ = median/0.6745 (Quiroga 2004) |
| Detect | `hp < -thr`, then track the minimum for 20 samples | WIN = 20 | 1 ms peak search, also acts as dead time |
| Features | after each new minimum, track the maximum that follows it | | positive peak and trough-to-peak width (samples) |
| SBP | `sb += abs(hp)`, emit `min(sb>>3, 65535)` every 200 frames | SBP_DEC = 200 | spike-band power, 100 Hz per channel (Nason et al. 2020) |

All filters use shifts and adds. The one multiply (the threshold, 22 x 8 bits) fits in logic. Detection is disabled for the first 4096 frames (205 ms) while the noise estimate settles.

The median tracker replaced a mean-of-abs(x) estimator. At equal false-event rates the two detect about equally well on the simulated data. The mean, however, is pulled up by the spikes themselves (here by about 23%), so its "4.5σ" was really about 5.5σ, and the error grows on busy channels.

**Waveform features.** The trough-to-peak width separates the two simulated cell classes: the median is 9 samples (0.45 ms) for pyramidal cells and 5 (0.25 ms) for fast-spiking interneurons, matching the 0.4–0.7 ms and 0.15–0.35 ms ranges in the literature. Width alone gives the cell type with 87% balanced accuracy. On the host, k-means on (trough, positive peak, width) per channel sorts events with 84% purity, against 76% with the trough alone and 70% without sorting (`evaluate.feature_stats`). The features cost 3 bytes per spike.

### Spike sorting (`rtl/dsp/sorter.sv`, model `sim/fpgaxon_sim/sorting.py`)

The host clusters a short recording per channel, using k-means on (trough, positive peak, 16 x width), and loads up to 4 centroids per channel with downlink command `30 ch slot pk pos width valid`. The chip then gives each spike the unit of the nearest valid centroid by L1 distance, which needs adders only. The unit ID (FF if the channel has no centroids) is the last byte of the spike packet.

The sorter works on events as they leave the FIFO, at the uplink's pace. It takes 3 clocks per slot (read, registered absolute differences, sum and compare), so 12 clocks per event. In an earlier placement right after the DSP, it had to finish within the 6-clock event spacing, and that broke timing at 24 MHz.

On held-out data (centroids learned on the first 30 s, chip rule applied to the last 30 s), purity is 84%, against 70% if every event on a channel is one unit. That matches offline k-means. `make sort` checks the RTL bit for bit with centroids loaded over the downlink. Sorting adds little to velocity decoding here (Kalman R²: SBP 0.56 / 0.76, SBP + sorted units 0.60 / 0.76, sorted units alone 0.18 / 0.02). This agrees with reports that BCI decoders do not need sorted units. Its use is in identifying units and cell types, not in decoding.

### Electrode impedance test (`rtl/dsp/zmeas.sv`, model `sim/fpgaxon_sim/impedance.py`)

Electrode impedance is the standard health check of a chronic array: it rises as tissue encapsulates the tips and jumps when a lead breaks, and it sets the thermal noise floor. The RHD2000 has the circuit for it (datasheet, "Electrode Impedance Test"): an 8-bit DAC (4.785 mV per step, 2-pole 10 kHz filter) drives the selected electrode through a series capacitor Cs of 0.1, 1 or 10 pF, so the test current is i = Cs dv/dt. A 1 kHz full-scale sine gives 0.38, 3.8 or 38 nA, and with the amplifiers' ±5 mV range 1 pF covers up to about 1.3 MΩ. The SPI master has to keep rewriting the DAC.

Writing `10 = 80 | pol << 2 | scale` starts a sweep. For each channel the front end sends impedance frames instead of the scan, `WRITE(5, DAC power + scale + en) WRITE(7, chan) WRITE(6, sine[k]) CONVERT(chan)`, which is 4 of the 16 word slots of a frame. The DAC steps through a 20-entry sine, which is 1 kHz at 20 kS/s, and every result comes back tagged with its table phase k. `zmeas` discards 200 samples (10 periods) while the electrode and filters settle. It then accumulates I = Σ x cos k and Q = Σ x sin k over 800 samples (40 periods), with tables scaled by 127, in 36 bits. The two 16 x 8 products use two of the UP5K's DSP blocks. It sends `05 ch I Q` and moves on. That takes 50 ms per electrode, 0.8 s for 16. Recording pauses meanwhile, and impedance samples never reach the DSP. At the end, register 5 is written back to 0 and the scan resumes.

The host computes V = 32 (Q + jI) / (127 x 800) ADC steps and Z = V / (j 2π f Cs x 127 x 4.785 mV), times one complex calibration factor per Cs. It then removes the 12 pF of amplifier, ESD and pad capacitance that the datasheet says sits across every electrode. `sim/zcheck_study.py` runs the measurement through a physical model:
- the DAC staircase and its filter
- Cs, a Pt electrode (spreading resistance plus constant-phase element, α 0.8), and the 12 pF
- the amplifier band (3rd-order Butterworth), the sampling instant, and saturation
- the recorded neural signal of that channel as background

Calibration uses a series RC test load. That matters: a plain resistor leaves a −3% bias on capacitive electrodes, because the staircase harmonics alias differently. With it, |Z| at 1 kHz is within 0.3% (median 0.1%) for 100–800 kΩ electrodes. The host auto-ranges from 10 pF down to 0.1 pF and keeps the largest current whose response stays under 3.5 mV. A lead that saturates even at 0.1 pF (above about 9 MΩ) is flagged open, and one under 20 kΩ is flagged shorted, so the host can mask both with `ch_mask`.

`make zcheck` runs `tb/tb_zcheck.sv`. It drives the full board top through its pins, with a behavioural RHD2216 on the SPI bus. The model answers impedance conversions of the selected channel with gain[ch] x (last DAC step) + noise, which is the current into a resistive electrode. The sweep is started by a real downlink command over the UART. `host/zcheck.py --check` requires the uplink's I and Q to equal the Python lock-in of the conversions the model logged, bit for bit, and the recovered gain to be within 1% for every channel. The testbench also checks the register 5 settings, that the test circuit is switched off afterwards, and that the scan resumes.

### Buffers

- **Event FIFO:** 64 x 76 bits. Events are dropped when it is full and counted in `ev_overflows`.
- **LFP and SBP buffers:** 2 banks x 16 words each. The DSP writes one bank while the packetizer reads the other. Frames overwritten before they are sent are counted in `lfp_overruns` and `sbp_overruns`.

### Uplink packets (`rtl/link/packetizer.sv`, `rtl/link/cobs_enc.sv`; parser in `sim/fpgaxon_sim/packets.py`)

Payload fields are big-endian. Each payload is followed by its CRC-16/CCITT-FALSE (poly 0x1021, init 0xFFFF), then COBS encoded and terminated with a single `00`.

| Packet | Payload bytes | Layout | On air |
|---|---|---|---|
| Spike | 12 | `01`, channel, timestamp[31:0], peak[15:0], positive peak[15:0], width, unit | 16 B |
| LFP | 35 | `02`, sequence[15:0], 16 x lfp[15:0] | 39 B |
| SBP | 35 | `03`, sequence[15:0], 16 x sbp[15:0] | 39 B |
| ACK | 3 | `04`, register, value | 7 B |
| Impedance | 10 | `05`, channel, I[31:0], Q[31:0] | 14 B |

LFP and SBP frames take priority over spikes, because they are periodic and only double-buffered. A receiver that loses or corrupts bytes discards that packet (CRC) and is back in sync at the next `00` (COBS). The host receiver (`host/receiver.py --corrupt`) demonstrates this.

### Downlink (`rtl/link/uart_rx.sv`, `rtl/link/cmd_dec.sv`)

Commands use the uplink's framing: payload + CRC-16, COBS encoded, ending in `00`. A register write is `10 addr data`. Frames with a bad CRC, a broken COBS code or an unknown layout are dropped and counted in `cmd_errors`, so line noise cannot reconfigure the implant. Every accepted write is answered with an ACK packet (`04 addr data`).

| Register | Reset | Meaning |
|---|---|---|
| 00 thr_mult | 107 | threshold = thr_mult/16 x median abs(hp), 107 = 4.5σ |
| 01 ctrl | 0F | bit 0 CAR, bit 1 LFP, bit 2 SBP, bit 3 spike events |
| 01 ctrl bit 4 | 0 | replay: samples come from the downlink instead of the front end |
| 02 / 03 ch_mask | FFFF | spike events per channel |
| 10 zcheck | 01 | bit 7 starts an impedance sweep; bits 2:0 {pol, scale}: Cs 00 = 0.1 pF, 01 = 1 pF, 11 = 10 pF |

**Replay (hardware in the loop).** In replay mode, a frame `20 | 16 x int16` is written into one bank of a double-buffered byte RAM. Only when its CRC is good is it handed to the core as channels 0..15, while the next frame arrives in the other bank. Front-end samples are discarded meanwhile. The DSP is driven by the data, not by the sample clock, so a replay at 1/7 of real time (1 Mbaud) gives exactly the real-time result. `host/hil.py` builds the stream and checks the chip's answer. `tb/tb_top.sv` runs it through the pins of `fpgaxon_top` (`make top`).

`tb/tb_cmd.sv` drives the UART line with valid writes mixed with corrupted, junk and truncated frames. `tb_core +nocar` reconfigures the core over this path before streaming.

### Data rates

| | Rate |
|---|---|
| Raw ADC data | 16 ch x 20 kS/s x 16 bit = 5.12 Mbit/s |
| LFP stream (500 Hz) | 39 B x 500 Hz = 156 kbit/s |
| SBP stream (100 Hz) | 39 B x 100 Hz = 31 kbit/s |
| Spike events (simulated, about 10 /s per channel) | about 20 kbit/s |
| Total uplink | about 208 kbit/s |
| UART capacity at 1 Mbaud | 800 kbit/s of payload |
| BLE, 247 B MTU + data length extension | 703 kbit/s (1M PHY), 1.33 Mbit/s (2M PHY), ideal |

LFP is still most of the uplink. Sending it only on demand would leave about 50 kbit/s, which fits even a default-MTU BLE link.

## Channel count

The core is generic in `N_CH`, which must be a power of two because CAR uses a shift. `make check32` simulates a 4 x 8 array (1,280 neurons) and checks the 32-channel core bit for bit. Decoding from SBP rises from R² 0.56 / 0.76 at 16 channels to 0.71 / 0.87 at 32.

For an RHD2132 on the board, the SPI scan of 32 x 37 clocks needs a 24 MHz system clock. `fpgaxon_top #(.N_CH(32))` takes it from the iCE40 PLL, the design's only vendor primitive (`make synth32`: 78% of logic cells, 26 block RAMs, 26.4 MHz against 24 MHz). An extra compare stage in the DSP was needed to close timing at 24 MHz. `make top32` checks the 32-channel board top through its pins. The LFP stream doubles to about 310 kbit/s, so at 32 channels LFP should be enabled only on demand (ctrl bit 1) to keep the BLE budget.

## FPGA implementation

Target: Lattice iCE40 UP5K, SG48 package, iCEBreaker board pinout. Toolchain: Yosys, nextpnr-ice40, icepack.

| Resource | Used |
|---|---|
| | 16 channels, 12 MHz | 32 channels, 24 MHz (PLL) |
|---|---|---|
| Logic cells | 4176 / 5280 (79%) | 4118 / 5280 (78%) |
| Block RAM (4 kbit) | 26 / 30 | 26 / 30 |
| DSP blocks | 4 / 8 | 4 / 8 |
| Max frequency | 26.5 MHz | 26.7 MHz |

Synthesis uses `synth_ice40 -dsp`, so multipliers go to the SB_MAC16 blocks: the lock-in's two products and the two threshold multiplies in `spike_dsp`. A first version of the lock-in used serial shift-add in logic and took about 800 more logic cells, filling 92% of the device.

**Why the iCE40:** an implant's power budget is set by heat. Through a Utah array, tissue warms by about 0.029 °C per mW (Kim 2007), so about 34 mW gives the commonly used 1 °C limit. The RHD2216 alone needs about 8 mW at this bandwidth and sample rate (datasheet formulas), so the digital side must stay at a few mW. The UP5K is one of the lowest-power FPGAs, comes in a 7 x 7 mm package, and has an open toolchain. It is a prototyping step: a production implant would use an ASIC, as Neuralink does (about 6 mW per 256-channel ASIC).

## Power, heat and battery (`sim/fpgaxon_sim/power.py`)

| | 16 ch as built | 16 ch, LFP on demand | 32 ch, LFP on demand |
|---|---|---|---|
| AFE (RHD2000 datasheet formula) | 7.6 mW | 7.6 mW | 12.9 mW |
| FPGA (estimate) | 2.0 mW | 2.0 mW | 2.0 mW |
| BLE SoC (estimate, by radio duty) | 9.5 mW | 5.7 mW | 5.9 mW |
| Regulator losses (estimate, 85%) | 3.4 mW | 2.7 mW | 3.7 mW |
| **Total** | **22 mW** | **18 mW** | **24 mW** |
| Tissue warming (0.029 °C/mW, Kim 2007) | +0.65 °C | +0.52 °C | +0.71 °C |
| Runtime on the coin cell (~49 mWh, estimate) | 2.2 h | 2.7 h | 2.0 h |

All three stay under the 1 °C limit (about 34 mW). The battery does not last: a cell that fits the 23 mm can gives only 2–3 hours. So the implant must be powered inductively most of the time, with the cell bridging gaps, much as BrainGate's wireless device ran 7 hours on a 200 mAh cell at 90 mW. Alternatively, power must drop by an order of magnitude, which needs an ASIC (Neuralink: about 6 mW per 256 channels).

The radio is the largest consumer. Sending LFP only on demand, and a narrower AFE band (3 kHz, 10 kS/s: Even-Chen 2020, which loses no decoding performance) save the most. The FPGA, BLE and battery figures are estimates, marked in the code. The AFE figure and the heating coefficient come from the literature.

## Verification

1. `sim/run_sim.py` generates neural data, runs the bit-exact Python model of the chip (`dsp_ref.py`), scores detection against ground truth, and trains the decoders.
2. `tb/tb_core.sv` replays the same ADC samples through the RTL and records the byte stream.
3. `sim/check_rtl.py` decodes it (COBS, CRC) and requires spike events, LFP and SBP frames to match exactly. It passes with CAR on and off, and with random output backpressure (`make check PLUSARGS="+nocar +stall"`).
4. `tb/tb_afe_spi.sv` runs the SPI master against a behavioural RHD2216. The model has the two-command pipeline, registers, the "INTAN" ROM and a calibration window. The testbench checks the init sequence, the register values, the wait before CALIBRATE, the 9 dummy commands, the CS-high time, and the tagging and order of every sample.
5. `tb/tb_top.sv` tests the whole board top level through its pins only. It sends replay-mode commands and 6,000 sample frames on `uart_rxd`, decodes `uart_txd`, and `host/hil.py --check` requires a bit-exact match with the model.
6. `tb/tb_zcheck.sv` runs an impedance sweep through the board top's pins against an RHD2216 model with the test circuit (see the impedance section). `host/zcheck.py --check` requires a bit-exact lock-in.
7. `tb/tb_uart_tx.sv` decodes the UART line back into bytes. `tb/tb_cmd.sv` checks the downlink, and `host/receiver.py` parses the RTL stream with and without injected bit errors (`make host`).

8. Formal proofs (`make formal`, SymbiYosys with ABC PDR), unbounded:
   - `cobs_enc`: for any packet stream of 1–6 bytes and any backpressure, the output decodes back to exactly the input, and `00` appears only as the delimiter. A cover trace shows the property is not vacuous.
   - `sync_fifo`: against a reference queue model, data comes out in order and unchanged, empty and full are exact, and pushes into a full FIFO are dropped.
   - `cmd_dec`, safety of the downlink: for any byte stream, a configuration register changes, a centroid is written, an impedance sweep (which pauses recording) starts, or an ACK is raised only right after a well-formed COBS frame that decodes to the right command with a correct CRC, and the new value is the frame's value. The harness decodes independently, with its own COBS decoder and the CRC residue test, and a cover trace shows a valid write is reachable. So no corrupted, truncated or forged frame can reconfigure the implant.

All testbenches run on Verilator (`--binary --timing`). `make lint` lints the full design with Verilator and checks that Yosys parses it.

## Decoder stability across days (`sim/cross_day.py`)

The same cells are recorded on two days. On day 2 the preferred directions have drifted by 20° rms (Perge et al. 2013), the array has moved 15 µm, and amplitudes have changed by 10%. The day-1 Kalman decoder is applied to day 2 three ways: unchanged, re-normalised, and retrained. Re-normalising means resetting the features' mean and scale from day-2 neural data alone, with no movement data needed. Retraining uses movement data from day 2.

| R² (vx / vy) on day 2 | day-1 decoder | re-normalised | retrained on day 2 |
|---|---|---|---|
| Spike-band power | 0.61 / 0.71 | 0.71 / 0.72 | 0.68 / 0.74 |
| Threshold crossings | 0.13 / 0.16 | 0.23 / 0.18 | 0.28 / 0.36 |

The SBP decoder survives the drift once re-normalised, which the implant can do unsupervised. Threshold crossings need retraining with fresh movement data. This matches the stability Nason et al. (2020) report for SBP, and it is another reason the chip sends SBP.

## Model assumptions and limitations

- Amplitude falls as `A0 / (1 + (r/35 µm)^2)`, with A0 lognormal per cell. This is a point-source simplification: Pettersen & Einevoll (2008) report a steeper fall-off far from the soma.
- Waveform widening with distance and the dendritic positive phase are tunable shapes, not fitted to recordings.
- The amplitude drop within a burst (20% per spike, recovering over 20 ms) is a placeholder; the literature gives no firm number.
- The distant population is modelled as shells of Poisson sources, not as simulated neurons. Neighbouring channels do not share distant sources, so CAR here only removes the explicitly common noise.
- The false-event metric counts every crossing not caused by a nearby simulated unit as false. Some of those are real spikes of distant cells.
- Decoding uses 16 channels. Real decoders use about 100, and Carmena (2003) found more than 30 neurons are needed for good predictions, so these R² values are a lower bound for the approach.
- Day-to-day drift is modelled once (`sim/cross_day.py`): PD rotation, a rigid array shift and an amplitude change. Chronic effects are limited to a uniform amplitude decline (`--months`, 2.4% per month, Chestek 2011) and dead electrodes (`--dead`). There is no tuning drift between days and no gliosis-specific change of waveform or impedance.
