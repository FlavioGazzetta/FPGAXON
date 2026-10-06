# FPGAXON architecture

## System

```
            ┌──────────────────────── implant ─────────────────────────┐
 electrodes │  16-ch AFE  ──SPI──►  FPGA (iCE40 UP5K)  ──UART──► radio │ ──► host
 4x4 array  │  amp + ADC            fpgaxon_core               (BLE,   │     decoder
            │  20 kS/s/ch           + afe_spi_master           planned)│
            │                       + uart_tx                          │
            └──────────────────────────────────────────────────────────┘
```

`fpgaxon_core` (DSP, FIFO, LFP buffer, packetizer) is synthesizable SystemVerilog with no vendor primitives. Only `fpgaxon_top.sv` and the pin file are board specific. Every state array is a synchronous-read RAM, which maps to block RAM on the FPGA and to SRAM macros on an ASIC.

## Recording core

### Datapath (`rtl/dsp/spike_dsp.sv`)

One shared datapath serves all channels. Per-channel state (153 bits) is held in a 16-entry RAM. Each sample takes 5 clock cycles: accept, read state, three compute stages, with write-back in the last stage. 16 channels at 20 kS/s need 1.6 M cycles/s, about 13% of a 12 MHz clock.

Per sample `x` (16-bit signed):

| Stage | Operation | Parameter | Meaning |
|---|---|---|---|
| High-pass 1 | `y1 = y1 - (y1>>>4) + x - x_prev` | K_HP = 4 | first order, about 205 Hz |
| High-pass 2 | same on `sat16(y1)` | K_HP = 4 | second order overall: spike band `hp` |
| LFP | `lp = lp + x - (lp>>>6)`, output `lp>>>6` | K_LP = 6 | about 50 Hz low-pass, decimated 20x to 1 kHz |
| Noise | `na = na + abs(hp) - (na>>10)` | K_N = 10 | running mean of abs(hp), 51 ms time constant |
| Threshold | `thr = ((na>>10) * 90) >> 4` | THR_MULT = 90 | 5.625 x mean abs(hp), about 4.5 sigma for Gaussian noise |
| Detect | `hp < -thr`, then track the minimum for 20 samples | WIN = 20 | 1 ms peak search, also acts as dead time |

All filters use shifts and adds only. The one multiply (threshold) is 17 x 8 bits and fits in logic. Detection is disabled for the first 4096 frames (205 ms) while the noise estimate settles.

Each spike event carries the frame index of the threshold crossing, the channel, and the peak value.

### Buffers

- **Event FIFO:** 64 x 52 bits. Events are dropped when it is full and counted in `ev_overflows`.
- **LFP buffer:** 2 banks x 16 words. The DSP writes one bank while the packetizer reads the other. A frame that is overwritten before it is sent is counted in `lfp_overruns`.

### Uplink packets (`rtl/link/packetizer.sv`, parser in `sim/fpgaxon_sim/packets.py`)

Fields are big-endian.

| Packet | Bytes | Layout |
|---|---|---|
| Spike | 8 | `A5`, `1c` (c = channel), timestamp[31:0], peak[15:0] |
| LFP | 36 | `5A`, `20`, sequence[15:0], 16 x lfp[15:0] |

LFP frames take priority because they are periodic and only double-buffered.

**Known weakness:** the sync bytes can appear inside the payload. The host parser resynchronizes on the sync-plus-type pair, which is adequate over a clean wire but not over a radio. CRC and COBS framing are planned.

### Data rates

| | Rate |
|---|---|
| Raw ADC data | 16 ch x 20 kS/s x 16 bit = 5.12 Mbit/s |
| LFP stream | 36 B x 1 kHz = 288 kbit/s |
| Spike events (simulated multi-unit activity) | about 42 kbit/s |
| Total uplink | about 330 kbit/s |
| UART capacity at 1 Mbaud | 800 kbit/s of payload |

LFP dominates the uplink. Sending LFP at 500 Hz, or with 12-bit samples, would roughly halve it if the radio budget is tight.

## Front-end interface (`rtl/afe/afe_spi_master.sv`)

Generic pipelined SPI front end: each 16-bit transaction sends `CONVERT(ch)` and returns the result of the previous conversion. SCLK is clk/2, and one transaction is 35 clock cycles, so a 16-channel scan takes 560 of the 600 clock cycles available per frame at 12 MHz. The command format needs adapting to whichever front-end chip is used.

## FPGA implementation

Target: Lattice iCE40 UP5K, SG48 package, iCEBreaker board pinout. Toolchain: Yosys, nextpnr-ice40, icepack.

| Resource | Used |
|---|---|
| Logic cells | 1835 / 5280 (34%) |
| Block RAM (4 kbit) | 15 / 30 |
| DSP blocks | 0 / 8 |
| Max frequency | 28 MHz (12 MHz required) |

**Why the iCE40:** an implant's power budget is set by heat; tissue warming is commonly limited to about 1 °C. That puts the whole device in the milliwatt range. The UP5K is one of the lowest-power FPGAs available, comes in a 7 x 7 mm package, and has an open toolchain. It is a prototyping step: a production implant would use an ASIC, which is far more power-efficient per channel.

## Verification

1. `sim/run_sim.py` generates neural data and runs the bit-exact Python model of the chip (`dsp_ref.py`).
2. `tb/tb_core.sv` replays the same ADC samples through the RTL and records the byte stream.
3. `sim/check_rtl.py` parses both outputs and requires spike events and LFP frames to match exactly. It passes, including with random backpressure on the output (`make check PLUSARGS=+stall`).
4. `tb/tb_afe_spi.sv` checks channel tagging and ordering of the SPI front-end master against a behavioural front-end model, and `tb/tb_uart_tx.sv` decodes the UART line back into bytes.

All testbenches run on Verilator (`--binary --timing`), and `make lint` lints the full design.

Detection quality is scored against ground truth: every simulated spike's time, neuron and amplitude on each channel is known.

## Model assumptions and limitations

- Extracellular amplitude falls off as `350 µV / (1 + (r / 35 µm)^2)`. This is a simplified point-source model; real waveforms also change shape with distance.
- Neurons are simulated only within 180 µm of each tip. More distant activity is modelled as band-limited noise.
- Directional tuning has no lag relative to movement; in real motor cortex, activity leads movement by about 100 ms.
- The mean-of-abs(x) noise estimator is pulled upward by large, frequent spikes, which raises the threshold slightly. A median-style estimator would be more robust.
- Decoding uses 16 channels of multi-unit activity. Real decoders typically use about 100 channels, so the R² here is a lower bound for the approach rather than a target.
