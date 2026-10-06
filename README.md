# FPGAXON

An open brain-computer interface implant, designed end to end: a model of the motor cortex, the neural recording chip that listens to it, and the physical implant that holds it.

The recording core is written in SystemVerilog and runs on a small, low-power FPGA (Lattice iCE40 UP5K). It is kept free of vendor-specific blocks so it can later move to a custom chip (SoC/ASIC).

![Implant on the left motor cortex](docs/images/overview.jpg)

> **Status:** simulated prototype. The RTL synthesizes and meets timing on the iCE40, and matches a Python golden model bit for bit. It has not yet run on a board, and the Bluetooth LE uplink is the next milestone (see [Roadmap](#roadmap)).

## How it works

```
 hand movement        motor cortex          electrodes + AFE         recording chip (FPGA)            host
 (reach task)  ──►  640 spiking neurons ──► 16 ch x 20 kS/s x 16 bit ──► filter, detect, compress ──► decode
                    tuned to velocity        5.12 Mbit/s raw              330 kbit/s uplink            velocity
```

1. **Brain model** ([sim/fpgaxon_sim](sim/fpgaxon_sim)). Izhikevich neurons (pyramidal cells and interneurons) placed around each electrode tip in layer 5 of motor cortex. Pyramidal cells are cosine-tuned to hand velocity during a center-out reaching task, with beta oscillations that drop during movement and sparse recurrent connections.
2. **Electrode and front end.** Each tip records nearby spikes (amplitude falling off with distance), background "hash" from distant cells, local field potential, thermal noise and mains pickup, digitized by a 16-bit ADC model.
3. **Recording chip** ([rtl/](rtl)). One time-multiplexed datapath serves all 16 channels:
   - second-order high-pass filter for the spike band, and a low-pass for LFP (decimated to 1 kHz)
   - adaptive threshold from a running estimate of noise (about 4.5 sigma)
   - negative threshold crossing, then a 1 ms peak search; each spike becomes an 8-byte event
   - packetizer that merges spike events and LFP frames into one uplink stream
4. **Decoder.** Ridge regression on binned spike counts recovers hand velocity from the chip's output alone.
5. **Implant model** ([blender/](blender)). The brain, skull, implant housing and electrode array at real scale, with the simulated neurons animated and electrode tips lighting up when the chip detects a spike.

## Results

| | |
|---|---|
| Spike detection (units above threshold) | 83% sensitivity, 0.07 false events/s per channel |
| Bandwidth | 5.12 Mbit/s raw to 330 kbit/s uplink (16x less) |
| Velocity decoding (held-out, 16 channels) | R² = 0.31 (x), 0.60 (y) |
| iCE40 UP5K usage | 34% logic cells, 15/30 block RAMs, 0 DSPs |
| Timing | 28 MHz achieved, 12 MHz required |
| RTL vs Python model | bit-exact on 30,000 frames (865 spikes, 1,500 LFP frames) |

What the chip sees on one channel, and what it extracts:

![Channel trace](docs/images/channel_trace.jpg)

Decoding hand velocity from the chip's output:

![Decoding](docs/images/decoding.jpg)

| Implant cutaway | Electrode array in cortex |
|---|---|
| ![Implant](docs/images/implant.jpg) | ![Array](docs/images/array.jpg) |

The implant is a 23 mm titanium can seated in the skull, holding a Li-ion cell, PCB (FPGA/SoC, 16-channel front end, power management, radio), charging coil and a ceramic lid that lets radio and charging fields through. A lead runs to a 4x4 array of 1.5 mm shanks (400 µm pitch) on the hand area of the left motor cortex.

## Running it

Requirements: Python 3 with numpy, scipy and matplotlib; [OSS CAD Suite](https://github.com/YosysHQ/oss-cad-suite-build) (Verilator 5, Yosys, nextpnr-ice40, icepack); Blender (tested with 5.3).

```bash
pip install -r sim/requirements.txt

make sim       # brain model + bit-exact chip model -> out/ (about 35 s)
make check     # RTL testbench on the simulated data, compared with the Python model
make lint      # Verilator lint of the whole design
make spi uart  # testbenches for the SPI front-end and UART
make synth     # synthesize, place and route for iCE40 UP5K -> syn/build/fpgaxon.bin
make blender   # build the 3D scene and render stills -> out/renders/
```

To use a real brain mesh instead of the procedural one, put `brain.glb`, `brain.obj`, `brain.stl` or `brain.ply` in [blender/assets/](blender/assets).

## Repository layout

| Path | Contents |
|---|---|
| [sim/](sim) | brain model, electrode/ADC model, bit-exact chip model, evaluation, decoder |
| [rtl/](rtl) | SystemVerilog: `common/` (sat, sync_fifo), `dsp/` (spike_dsp), `link/` (packetizer, uart_tx), `afe/` (afe_spi_master), `top/` (fpgaxon_core, portable; fpgaxon_top, board) |
| [tb/](tb) | testbenches |
| [syn/](syn) | iCE40 pin constraints |
| [blender/](blender) | scene builder |
| [docs/](docs) | [architecture notes](docs/architecture.md) |

## Roadmap

- [ ] Bluetooth LE uplink: BLE module fed by the packetizer, plus a live receiver and decoder on the host
- [ ] Packet framing with CRC and COBS
- [ ] Hardware-in-the-loop: replay simulated neural data into the FPGA on an iCEBreaker board
- [ ] Noise estimator that is robust to large spikes; on-chip spike sorting
- [ ] Stimulation path for closed-loop operation
- [ ] Real brain mesh, parametric CAD for the housing, KiCad PCB
- [ ] ASIC flow (OpenLane, sky130) for area and power numbers
