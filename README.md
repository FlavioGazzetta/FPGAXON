# FPGAXON

An open brain-computer interface implant, designed end to end: a model of the motor cortex, the neural recording chip that listens to it, and the physical implant that holds it.

The recording core is written in SystemVerilog and runs on a small, low-power FPGA (Lattice iCE40 UP5K). It is kept free of vendor-specific blocks so it can later move to a custom chip (SoC/ASIC).

![Implant on the left motor cortex](docs/images/overview.jpg)

> **Status:** simulated prototype. The RTL synthesizes and meets timing on the iCE40, matches a Python golden model bit for bit, and talks to a behavioural model of the Intan RHD2216 front end. It has not yet run on a board; hardware-in-the-loop and the Bluetooth LE uplink are next (see [Roadmap](#roadmap)).

## The implant

| Implant cutaway | Exploded view |
|---|---|
| ![Implant](docs/images/implant.jpg) | ![Exploded](docs/images/exploded.jpg) |

The implant is a 23 x 7 mm titanium can seated flush in a craniotomy. It holds a Li-ion cell, the routed implant board from [hardware/implant](hardware/implant) (RHD2132 front end and iCE40 FPGA on one face, nRF52832 radio, antenna and power on the other), and a flat charging coil on ferrite. Its alumina lid lets the radio and charging fields through, and platinum feedthroughs pass the signals out. A polyimide lead with a service loop runs through the opened dura to a 4x4 array of 1.5 mm shanks (400 µm pitch) on the hand area of the left motor cortex, with platinum tips in layer 5.

## How it works

```
 hand movement      motor cortex             electrodes + AFE            recording chip (FPGA)              host
 (reach task) ──► 640 simulated neurons ──► 16 ch x 20 kS/s x 16 bit ──► CAR, filter, detect, SBP, ──► CRC check,
                  + distant population       Intan RHD2216 over SPI       LFP, CRC + COBS framing        Kalman decoder
                                             5.12 Mbit/s raw              208 kbit/s uplink              hand velocity
```

1. **Brain model** ([sim/fpgaxon_sim](sim/fpgaxon_sim)). Izhikevich neurons around each electrode tip in layer 5 of motor cortex: regular-spiking and intrinsically bursting pyramidal cells and fast-spiking interneurons. Pyramidal cells are cosine-tuned to hand velocity during a center-out reaching task and lead the movement by 100–150 ms. Beta oscillations drop during movement.
2. **Electrode and front end.** Each tip records nearby spikes whose amplitude falls with distance (per-cell lognormal, about 60 µV at 50 µm). Waveforms widen with distance and pick up a positive phase along apical dendrites. Spikes shrink within bursts, and amplitudes wobble with brain micromotion (respiration, heartbeat, drift). The background "hash" is the shot noise of tens of thousands of distant cells, whose rates follow the task. Also modelled: thermal noise from the electrode impedance, amplifier noise, common reference noise, LFP, mains pickup, electrode DC offset and occasional motion artifacts. The amplifier's passband (1 Hz–7.5 kHz) and the 16-bit ADC come last. Parameters are taken from the literature: see [docs/literature.md](docs/literature.md).
3. **Recording chip** ([rtl/](rtl)). One time-multiplexed datapath serves all 16 channels:
   - SPI master for the Intan RHD2216: power-up sequence, calibration, chip ID check, and correct tagging through the chip's two-command result pipeline
   - common-average reference, which removes noise and artifacts shared by all channels
   - second-order high-pass for the spike band, and a low-pass for LFP (decimated to 500 Hz)
   - adaptive threshold at 4.5σ, with σ from a running median of |x| (robust to the spikes themselves)
   - negative threshold crossing, then a 1 ms peak search that also measures each spike's positive peak and trough-to-peak width (waveform features for cell typing and spike sorting on the host)
   - spike-band power (mean |x| per 10 ms per channel), the most informative low-power feature for decoding
   - on-chip spike sorting: each spike is assigned to the nearest of up to 4 per-channel unit centroids, which the host learns from a short recording and loads over the downlink
   - packetizer with CRC-16 per packet and COBS framing, so the host resynchronises after any corrupted byte
   - downlink: threshold, CAR, stream enables and channel mask are set by CRC-checked commands over the UART, each acknowledged
   - replay mode: ADC frames can come over the downlink instead of the front end, for hardware-in-the-loop tests
   - electrode impedance test: on command, the chip drives a 1 kHz sine from the Intan chip's DAC through its series capacitor into each electrode in turn, and demodulates the response with an on-chip lock-in; the host turns the result into |Z| and phase and flags open or shorted leads
4. **Implant firmware** ([fw/](fw)). Zephyr application for the nRF52832 BLE chip: it loads the FPGA's bitstream at boot, relays the packet stream to the host over Bluetooth, passes host commands back to the FPGA, and manages recording, battery and charger. Built and host-tested; not yet run on hardware.
5. **Host** ([host/](host)). Receiver that checks and decodes the stream live from the UART (or a recording), and a Kalman filter that decodes hand velocity from the chip's output.
6. **Implant model** ([blender/](blender)). A real head, skull and brain (modelled on an MRI scan, CC0), implant housing with the routed board exported from KiCad, and electrode array, all at real scale, with the simulated neurons animated and electrode tips lighting up when the chip detects a spike.

## Results

With 16 channels, threshold crossings alone decode poorly (R² ≈ 0.0 / 0.2), while spike-band power, which also captures the many small distant units, decodes well. This matches Nason et al. (2020) and is why the chip sends SBP.

What the chip sees on one channel, and what it extracts:

![Channel trace](docs/images/channel_trace.jpg)

Decoding hand velocity from the chip's output:

![Decoding](docs/images/decoding.jpg)

![Electrode array in motor cortex](docs/images/array.jpg)

The simulated neurons firing, slowed down 10x. A tip glows when the chip reports a spike on that channel, coloured by the unit the on-chip sorter assigned (cyan, magenta, green, yellow for units 0 to 3, orange if unsorted) (`make anim`):

![Array animation](docs/images/array_anim.gif)

The numbers:

| | |
|---|---|
| Spike detection | 97% of spikes from units ≥ 120 µV, 83% from units ≥ 80 µV, 0.08 false events/s per channel |
| Common-average reference | false events 3x lower (0.25 → 0.08 /s per channel), threshold 10% lower |
| Bandwidth | 5.12 Mbit/s raw to 208 kbit/s uplink (25x less), within BLE throughput |
| On-chip spike sorting (held out) | purity 84% vs 70% unsorted, centroids learned on the first 30 s and applied by the chip to the last 30 s |
| Waveform features | trough-to-peak width 0.45 ms (pyramidal) vs 0.25 ms (interneurons): cell type from width 87% (balanced); host k-means sorting purity 84% (trough only: 76%, unsorted: 70%) |
| Velocity decoding (held-out, 16 channels, Kalman filter) | R² = 0.56 (x), 0.76 (y) from spike-band power; 0.53 / 0.79 from spikes + SBP + LFP |
| Electrode impedance (`make zcheck`, `sim/zcheck_study.py`) | 0.8 s per sweep of 16 electrodes; |Z| at 1 kHz within 0.3% (median 0.1%) for 100–800 kΩ electrodes in the physical model, open and shorted leads flagged; lock-in bit-exact through the chip's pins |
| iCE40 UP5K usage | 79% logic cells, 26/30 block RAMs, 4/8 DSPs (16 ch); 78% at 32 ch |
| Timing | 26.5 MHz achieved, 12 MHz required (16 ch); 26.7 MHz against 24 MHz from the PLL (32 ch) |
| RTL vs Python model | bit-exact on 30,000 frames, with and without CAR and with random backpressure; full chip through its UART pins (replay) bit-exact on 6,000 frames |
| Decoding vs channels (Kalman, SBP, mean R²) | 4 ch: 0.28, 8 ch: 0.45, 12 ch: 0.59, 16 ch: 0.66, still rising |
| 32 channels (4 x 8 array, `make check32`, `make top32`, `make synth32`) | core and board top bit-exact; Kalman R² 0.71 / 0.87 from SBP; fits the iCE40 with the PLL at 24 MHz |
| Next-day stability (`make crossday`: preferred directions drift 20°, array moves 15 µm) | SBP decoder from day 1, only re-normalised: R² 0.71 / 0.72 (retrained: 0.68 / 0.74); threshold crossings drop to 0.23 / 0.18 (retrained: 0.28 / 0.36) |
| Aged implant (`--months 24`, Chestek 2011 decline) | R² 0.44 / 0.66; with 3 dead electrodes (`--dead 3,7,11`) 0.34 / 0.57 |
| Power budget | about 22 mW (AFE 7.6, FPGA ~2, BLE ~9.5, losses) → +0.65 °C, under the 1 °C limit; a coin cell lasts only 2–3 h, so inductive power is needed |
| Formal verification | proven for all time (SymbiYosys, ABC PDR): COBS encoder round trip, FIFO, and that no corrupted downlink frame can change the configuration |
| Uplink robustness | every packet hit by injected bit errors is rejected by its CRC, and parsing resumes at the next packet |

## Running it

Requirements: Python 3 with numpy, scipy and matplotlib; [OSS CAD Suite](https://github.com/YosysHQ/oss-cad-suite-build) (Verilator 5, Yosys, nextpnr-ice40, icepack); Blender (tested with 5.3).

```bash
pip install -r sim/requirements.txt

make sim       # brain model + bit-exact chip model + decoders -> out/ (about 45 s)
make check     # RTL testbench on the simulated data, compared with the Python model
make test      # check + sorting, SPI/Intan, UART, downlink, host-receiver, full-chip replay and impedance tests, formal proofs
make formal    # formal proofs only
make lint      # Verilator lint of the whole design
make sort      # learn sorting centroids, load them over the downlink, check the sorted stream
make fw-test   # firmware core tests on the host
make fw        # nRF52832 firmware (needs the Zephyr setup in fw/README.md)
make venv      # Python environment with bleak for the Bluetooth host tools
.venv/bin/python host/ble_link.py --scan                          # look for the implant
.venv/bin/python host/receiver.py --ble --decoder out/decoder.npz  # live decoding over Bluetooth
make zcheck    # electrode impedance sweep through the full chip with an RHD model on SPI
make check32   # the core at 32 channels (4 x 8 array) against the model
make synth     # synthesize, place and route for iCE40 UP5K -> syn/build/fpgaxon.bin
make blender   # build the 3D scene and render stills -> out/renders/ (about 2 min, exports the board with make pcb3d)
```

On an iCEBreaker without a front end, `python3 host/hil.py --samples out/samples.hex --serial /dev/ttyUSB1` replays the simulated recording through the chip and checks its output bit for bit (`make top` runs the same test in simulation).

Variants: `make check PLUSARGS="+nocar +stall"` switches CAR off over the downlink and adds random output backpressure. `python3 host/receiver.py --serial /dev/ttyUSB1 --decoder out/decoder.npz --set thr=96` configures and decodes a live board, and `python3 host/zcheck.py --serial /dev/ttyUSB1` measures the electrode impedances.

To use a real brain mesh instead of the procedural one, put `brain.glb`, `brain.obj`, `brain.stl` or `brain.ply` in [blender/assets/](blender/assets). With the Blender MCP server running, `main(["--live", ...])` from `blender/build_scene.py` builds the scene into its own `FPGAXON` scene of an open Blender.

## Repository layout

| Path | Contents |
|---|---|
| [sim/](sim) | brain model, electrode/AFE/ADC model, bit-exact chip model, evaluation, decoders |
| [rtl/](rtl) | SystemVerilog: `common/` (sat, sync_fifo), `dsp/` (car, spike_dsp, sorter, zmeas), `link/` (packetizer, cobs_enc, cmd_dec, uart_tx, uart_rx), `afe/` (afe_spi_master), `top/` (fpgaxon_core, portable; fpgaxon_top, board) |
| [tb/](tb) | testbenches, including a behavioural Intan RHD2216 |
| [fw/](fw) | nRF52832 firmware (Zephyr): FPGA configuration, BLE relay, power management |
| [host/](host) | uplink receiver, online decoder, BLE link |
| [syn/](syn) | iCE40 pin constraints |
| [hardware/implant/](hardware/implant) | KiCad 10 schematic and routed 6-layer 21.5 mm round PCB of the implant (RHD2132, iCE40UP5K, nRF52832), generated from `design.py` |
| [blender/](blender) | scene builder |
| [docs/](docs) | [architecture](docs/architecture.md), [block diagram](docs/architecture.drawio) (draw.io), [literature and parameters](docs/literature.md) |

## Roadmap

- [x] Packet framing with CRC and COBS
- [x] Noise estimator that is robust to large spikes
- [x] Common-average reference, spike-band power
- [x] Intan RHD2000 protocol (init, calibration, two-command pipeline)
- [x] Hardware-in-the-loop path: replay simulated data into the chip over the UART (`host/hil.py`), verified in simulation through the chip's pins
- [ ] Run it on an iCEBreaker board
- [x] Bluetooth LE uplink: nRF52832 firmware that configures the FPGA and relays its stream (compiles, host-tested; not yet on hardware)
- [x] Downlink for configuration (threshold, CAR, stream enables, channel mask)
- [x] Waveform features per spike (positive peak, trough-to-peak width)
- [x] On-chip spike sorting (nearest centroid on waveform features, centroids from the host)
- [x] Electrode impedance test (Intan on-chip current generator, lock-in on the FPGA)
- [ ] Stimulation path for closed-loop operation
- [x] Real head, skull and brain mesh (MRI based, CC0)
- [x] KiCad schematic and routed 6-layer HDI PCB of the implant (own grid router, DRC clean)
- [ ] Parametric CAD for the housing
- [ ] ASIC flow (OpenLane, sky130) for area and power numbers
