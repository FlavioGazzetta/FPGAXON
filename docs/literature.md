# FPGAXON literature reference

A numbers-first summary of published work, for making the simulator more realistic and improving the recording hardware. Every number has a source. Some entries are tagged:

- **[derived]**: my own arithmetic from cited values. The source does not state the number.
- **[unconfirmed]**: the number comes from memory or a secondary source, and I did not check it against the primary text. Treat it as a placeholder until someone checks it.

Sources were read in November 2026.

---

## 1. Neuralink

**Reference:** Musk E, Neuralink. "An integrated brain-machine interface platform with thousands of channels." *J Med Internet Res* 21(10):e16194, 2019. doi:[10.2196/16194](https://doi.org/10.2196/16194). Numbers were read from the bioRxiv version, doi:[10.1101/703801](https://doi.org/10.1101/703801).

| Parameter | Value | Source |
|---|---|---|
| Threads per array | 48 or 96 | Musk 2019 |
| Electrodes per thread | 32; up to 3,072 per array | Musk 2019 |
| Thread width / thickness / length | 5–50 µm / 4–6 µm / ~20 mm | Musk 2019 |
| Electrode pitch | 50 µm ("linear edge" probe), 75 µm ("tree" probe) | Musk 2019 |
| Electrode area | not stated | Musk 2019 |
| Impedance at 1 kHz | PEDOT:PSS 36.97 ± 4.68 kΩ (n = 257); IrOx 56.46 ± 7.10 kΩ (n = 588) | Musk 2019 |
| ASIC | 256 analog pixels per ASIC; 12 ASICs for 3,072 channels | Musk 2019 |
| ADC | 10 bit at 19.3 kHz | Musk 2019 |
| Analog pixel | amplifies signals below 10 µVrms; gain and filters can be calibrated; input-referred noise not stated | Musk 2019 |
| Power | 5.2 µW per analog pixel; ~6 mW per ASIC including clock drivers | Musk 2019 |
| Raw data rate | ~593 Mbit/s for 3,072 ch × 19.3 kHz × 10 bit **[derived]**; streamed over USB-C | Musk 2019 |
| Spike detection | "custom online spike detection software" running off the implant; algorithm not described; permissive threshold with ~0.2 Hz false positives; channels with >0.35 Hz counted as spiking | Musk 2019 |
| Spiking yield | 45.6 ± 0.03 % of channels (19 surgeries), up to 70 % | Musk 2019 |
| N1 implant | 1,024 electrodes on 64 threads; onboard battery recharged by an inductive charger | Neuralink, [PRIME study progress update](https://neuralink.com/blog/prime-study-progress-update/) |
| N1 data budget | ~200 Mbit/s raw (1,024 ch × 20 kHz × 10 bit); radio ~1 Mbit/s, so needs >200× compression in under 1 ms latency and under 10 mW including the radio | Neuralink, [Compression Challenge](https://content.neuralink.com/compression-challenge/README.html) (2024) |
| PRIME, first participant | 4.6 bit/s initially; threads retracted and bit rate fell to about 2; after the recording algorithm was made "more sensitive to neural population signals", it reached 8.0 bit/s (a mouse gives ~10 bit/s) | Neuralink, [PRIME update, May 2024](https://neuralink.com/blog/prime-study-progress-update-user-experience/) |
| N1 on-chip spike detection, BLE | **[unconfirmed]**: only secondary press mentions on-chip spike detection, compression and a Bluetooth link to a phone. Neuralink has not published the algorithm. | e.g. All About Circuits |

The PRIME update shows that a decoder which relies only on sorted spikes or fixed thresholds is fragile when electrodes move. Neuralink moved toward population or power signals. Nason 2020 (section 3) is the published version of that idea.

## 2. Other platforms and the Intan RHD2000

| Platform | Key numbers | Source |
|---|---|---|
| Utah array | 10 × 10 shanks at 400 µm pitch; length 0.5–1.5 mm (research) or 1.0–1.5 mm (clinical); Pt tips; impedance 100–800 kΩ at 1 kHz (NeuroPort page; 20–800 kΩ on the research page) | [Blackrock NeuroPort](https://blackrockneurotech.com/products/neuroport-electrode/); Borton 2013. Original paper: Maynard et al. 1997, *EEG Clin Neurophysiol* 102:228, doi:[10.1016/S0013-4694(96)95176-0](https://doi.org/10.1016/S0013-4694(96)95176-0) (not read) |
| Neuropixels 1.0 | 960 sites, 384 channels; 10 mm × 70 µm × 24 µm shank; 12 × 12 µm TiN sites, ~150 kΩ; AP band 0.3–10 kHz at 30 kS/s; LFP band 0.5–500 Hz at 2.5 kS/s; 10-bit ADC; noise 5.9 µVrms (AP) and 9.2 µVrms (LFP); 163.8 Mbit/s; ~15 mW total (~39 µW/ch **[derived]**) | Jun et al. 2017, *Nature* 551:232, doi:[10.1038/nature24636](https://doi.org/10.1038/nature24636); [imec NP1.0 datasheet](https://www.neuropixels.org/_files/ugd/328966_c5e4d31e8a974962b5eb8ec975408c9f.pdf) |
| Neuropixels 2.0 | 1 or 4 shanks at 250 µm spacing; 1,280 sites per shank (5,120 total), 384 channels; one band 0.5 Hz–10 kHz at 30 kS/s, 14 bit; AP noise 7.2 µVrms (channel only) or 8.2 µVrms (with electrode); base 36.5 mW | Steinmetz et al. 2021, *Science* 372:eabf4588, doi:[10.1126/science.abf4588](https://doi.org/10.1126/science.abf4588) |
| BrainGate wireless (monkey) | 100 ch; 0.1 Hz–7.8 kHz; 12 bit at 20 kS/s; 24 Mbit/s over 3.2/3.8 GHz FSK; 90.6 mW total; 200 mAh Li-ion lasts ~7 h; 2 MHz inductive recharge in ~2 h; noise 8.6 µVrms | Borton et al. 2013, *J Neural Eng* 10:026010, doi:[10.1088/1741-2560/10/2/026010](https://doi.org/10.1088/1741-2560/10/2/026010) |
| BrainGate wireless (human) | 96 ch per device, two devices; 1 Hz–7.8 kHz; 12 bit at 20 kS/s; 3.3/3.5 GHz; primary (non-rechargeable) cell; spike-band noise 6.5 µV wired vs 9.9 µV wireless; 24 h continuous recording at home | Simeral et al. 2021, *IEEE TBME* 68:2313, doi:[10.1109/TBME.2021.3069119](https://doi.org/10.1109/TBME.2021.3069119) |
| Harrison amplifier | 2.2 µVrms, 80 µW, 0.025 Hz–7.2 kHz **[unconfirmed: secondary snippets]** | Harrison & Charles 2003, *IEEE JSSC* 38:958, doi:[10.1109/JSSC.2003.811979](https://doi.org/10.1109/JSSC.2003.811979) |
| Harrison 100-electrode chip | 88 amplifiers, 5.1 µVrms, 12.8 µA each; one 1-bit comparator per channel with a fixed threshold set by a 7-bit DAC; one raw channel through a 10-bit, 15 kS/s ADC; 330 kbit/s over 433 MHz FSK; 13.5 mW from a 2.64 MHz inductive link | Harrison et al. 2007, *IEEE JSSC* 42:123, doi:[10.1109/JSSC.2006.886567](https://doi.org/10.1109/JSSC.2006.886567) (numbers from the group's [conference paper](https://collections.lib.utah.edu/dl_files/bf/2f/bf2f22dce10ea65be4defec968a4b3a7f4345c66.pdf) on the same chip) |

### Intan RHD2000 (RHD2216 = 16 differential channels, RHD2132 = 32 unipolar channels)

All values are from the [Intan RHD2000 series datasheet](https://intantech.com/files/Intan_RHD2000_series_datasheet.pdf), which I read in full.

**Analog and ADC**

| Parameter | Value |
|---|---|
| Input-referred noise | 2.4 µVrms typical (varies by less than 15 % with bandwidth) |
| ADC resolution and step | 16 bit; 0.195 µV per LSB at the electrode; midband gain 192 V/V |
| Input range | ±5.0 mV AC; DC offset up to ±0.4 V is rejected (DC gain is 0) |
| Maximum ADC rate | 1.05 MS/s in total, i.e. 30 kS/s per channel for 32 channels plus 3 auxiliary slots |
| Amplifier bandwidth | upper cutoff 100 Hz–20 kHz and lower cutoff 0.1–500 Hz, set by on-chip registers; 3rd-order Butterworth roll-off above the upper cutoff |
| CMRR / crosstalk | 82 dB / −68 dB |

**Electrode impedance test** (datasheet, "On-Chip AC Current Waveform Generator", "Electrode Impedance Test", registers 5–7)

| Fact | Value |
|---|---|
| Waveform generator | 8-bit DAC, 0 to 255/256 x 1.225 V, 4.785 mV per step, followed by a two-pole 10 kHz low-pass |
| Series capacitor Cs | register 5 Zcheck scale: 00 = 0.1 pF, 01 = 1.0 pF, 11 = 10 pF; i(t) = Cs dv/dt |
| Test current, 1 kHz full-scale sine | 0.38 nA (0.1 pF), 3.8 nA (1 pF), 38 nA (10 pF) |
| Register 5 | D6 DAC power (120 µA when on), D5 load (test only, keep 0), D4:3 scale, D2 conn all (electroplating only), D1 sel pol (RHD2216: 0 = in+, 1 = in−), D0 Zcheck en |
| Registers 6, 7 | 6 = DAC value, which "must be updated at regular intervals"; 7 = amplifier select (6 bits) |
| Range limit | amplifiers saturate beyond ±5.0 mV |
| Parasitics | amplifier 10 pF + ESD 0.4 pF + pad and package about 1.6 pF ≈ 12 pF (13 MΩ at 1 kHz) in parallel with each electrode |
| Method | Z = peak voltage / peak current of the AC response (no DC current) |

**Power**

Supply current is the sum of these terms:

| Term | Current |
|---|---|
| Amplifier array, quiescent | 200 µA |
| Each amplifier | 7.6 µA per kHz of upper cutoff |
| ADC, quiescent | 510 µA |
| ADC and MUX, dynamic | 2.14 µA per kS/s of total sample rate |
| LVDS signalling | +5.7 mA |
| Impedance-test DAC | 120 µA |
| Temperature sensor | 70 µA |
| Supply sensor and each auxiliary input | 10 µA each |
| Datasheet worst case (32 ch, 30 kS/s, 10 kHz, LVDS) | 37.3 mW |

**SPI electrical**

| Parameter | Value |
|---|---|
| Format | 16-bit words, MSB first, CPOL = 0, CPHA = 0 |
| Clock edges | the chip samples MOSI on the rising SCLK edge; the master samples MISO on the rising edge |
| CS | must go high between every 16-bit word |
| SCLK | at least 40 ns period (25 MHz maximum); high and low at least 20 ns each |
| CS setup | CS low to SCLK high at least 20 ns; SCLK low to CS high at least 20 ns |
| **CS high time (tCSOFF)** | **at least 154 ns** |
| MOSI setup | at least 10 ns |
| MISO output delay | at most 12 ns |

**Pipeline latency.** "Each command sent over the MOSI line generates a 16-bit result that is transmitted over the MISO line **two commands later**." CONVERT(C) samples channel C on the falling edge of the *next* CS. The conversion runs during the following 16 SCLKs, and the result is shifted out during the 16 SCLKs after that. In a round-robin loop, the word read during command *n* is the result of command *n − 2*. The chip has no clock of its own, so the rate of CONVERT commands sets the sample rate.

**Command words**

| Command | Bits [15:0] | Result |
|---|---|---|
| CONVERT(C) | `0 0 C5..C0 0000000 H` (C = 0–31 amplifiers, 32–34 auxiliary inputs, 48 supply, 49 temperature; C = 63 steps to the next channel) | A[15:0] |
| CALIBRATE | `0101 0101 0000 0000` = 0x5500 | MSB is 0 in two's-complement mode, 1 otherwise; other bits 0 |
| CLEAR | `0110 1010 0000 0000` = 0x6A00 | same as CALIBRATE |
| WRITE(R,D) | `1 0 R5..R0 D7..D0` | 0xFF in the upper byte, D echoed in the lower byte |
| READ(R) | `1 1 R5..R0 0000 0000` | 0x00 in the upper byte, D in the lower byte |

- Setting H = 1 in CONVERT resets that channel's DSP high-pass state, which helps recovery after an artifact.
- Send at least one CONVERT(0) before using CONVERT(63), because the MUX state is undefined at power-up.

**Output format (Register 4).** Bit 7 = weak MISO, bit 6 = **twoscomp**, bit 5 = absmode, bit 4 = DSPen, bits [3:0] = DSP cutoff N.

- twoscomp = 1: signed two's complement, baseline = 0.
- twoscomp = 0 (default in the example init): unsigned offset binary, baseline = 0x8000.
- Auxiliary and sensor channels (C > 31) are always unsigned.
- absmode returns |x|.

**On-chip DSP high-pass.** A first-order IIR per channel with fc = kfreq · f_sample, where kfreq = ln(2^N / (2^N − 1)) / 2π.

- N = 4: kfreq = 0.01027, so **205 Hz at 20 kS/s**.
- N = 11: kfreq = 0.00007773, so 1.55 Hz at 20 kS/s.
- N = 12: kfreq = 0.00003886, so 0.78 Hz at 20 kS/s.
- N = 0: differentiator (current sample minus previous sample).
- The output saturates rather than wrapping.
- The filter only works correctly if every channel is sampled at exactly the same steady rate.

**Initialization sequence (datasheet example)**

1. Power up and send two dummy reads: `READ(63)`, `READ(63)`.
2. `WRITE(0,0xDE)`: ADC reference BW = 3, amp Vref on, comparator bias = 3, comparator select = 2, fast settle off.
3. `WRITE(1,0x42)` and `WRITE(2,0x04)`: ADC buffer bias and MUX bias. These values are tuned for ≥700 kS/s and "work fine" at lower rates. To save power, use the datasheet table for the total rate: ≤350 kS/s → buffer bias 4, MUX 18; ≤440 kS/s → 3, 16.
4. `WRITE(3,0x00)`.
5. `WRITE(4,0x80)` (offset binary, DSP off), or for example `0x9C` (DSP on, N = 12).
6. `WRITE(5,0x00 or 0x40)`, `WRITE(6,0x80)`, `WRITE(7,0x00)`.
7. `WRITE(8,0x16)`, `WRITE(9,0x80)`, `WRITE(10,0x17)`, `WRITE(11,0x80)`: upper cutoff 7.5 kHz.
8. `WRITE(12,0x2C)`, `WRITE(13,0x86)`: lower cutoff 1.0 Hz.
9. `WRITE(14..17,0xFF)`: power up amplifiers 0–31.
10. Finish register writes at least 100 µs before calibration. Amp Vref also needs at least 100 µs after power-up.
11. `CALIBRATE`, then **9 dummy commands** (for example `READ(63)` × 9). The chip ignores those 9 commands while calibration runs.

**Sampling loop.** Send 16 or 32 CONVERTs plus a fixed 1–3 auxiliary slots per frame, so the sample rate stays constant. For example, 35 commands per frame at 35 × R gives a per-channel rate of R.

## 3. Spike detection in hardware

| Item | Value | Source |
|---|---|---|
| Median noise estimate | σ_n = median(\|x\|)/0.6745; threshold = 4σ_n. Robust to high firing rates, unlike the RMS estimate. **[unconfirmed]**: the formula and the 4× factor are standard but I read only the abstract this session. | Quiroga, Nadasdy & Ben-Shaul 2004, *Neural Comput* 16:1661, doi:[10.1162/089976604774201631](https://doi.org/10.1162/089976604774201631) |
| Mean-absolute vs RMS for Gaussian noise | mean\|x\| = 0.798σ and median\|x\| = 0.6745σ, so 4.5σ = 5.64·mean\|x\| = 6.67·median\|x\| **[derived: Gaussian statistics]** | — |
| NEO / TEO | ψ[n] = x[n]² − x[n−1]·x[n+1]; emphasizes high-frequency, high-energy events. **[unconfirmed]**: DOI not checked. | Mukhopadhyay & Ray 1998, *IEEE TBME* 45:180 |
| Threshold in BCI practice | −4.5 × RMS on unsorted threshold crossings after a 250 Hz–7.5 kHz digital band-pass (30 kS/s) | Gilja et al. 2012, *Nat Neurosci* 15:1752, doi:[10.1038/nn.3265](https://doi.org/10.1038/nn.3265) |
| Optimal multiplier | swept from −6 to −1 × RMS; the best value depends on bandwidth and noise; baseline −4.5 × RMS | Even-Chen et al. 2020 (below) |
| Power-saving design (Even-Chen) | Baseline systems: 3 µVrms, 0.3–7.5 kHz, 16 bit, 30 kS/s. | Even-Chen et al. 2020, *Nat Biomed Eng* 4:984, doi:[10.1038/s41551-020-0595-9](https://doi.org/10.1038/s41551-020-0595-9) |
| | Decoding is unaffected down to a band of about 0.5–3 kHz with fs = 3 × the upper cutoff, and flat for ≥7 SNR-bits. | |
| | Sending a **1-bit threshold-crossing flag per channel per 1 ms** works (spike error up to 10⁻³ tolerated): 1 kbit/s per channel, so 1,000 channels need 1 Mbit/s. | |
| | Power is ~10× lower than 10-bit/20 kS/s systems and ~100× lower than 16-bit/30 kS/s systems. On-chip detection while keeping the wide band saves only ~2×. | |
| Spike band power (Nason) | Feature: mean of \|x\| in the 300–1000 Hz band (2nd-order Butterworth), sampled at 2 kS/s, in 50 ms bins. | Nason et al. 2020, *Nat Biomed Eng* 4:973, doi:[10.1038/s41551-020-0591-0](https://doi.org/10.1038/s41551-020-0591-0) |
| | The 300–1000 Hz band holds 25–45 % of spike power and keeps 95 % of the decoding performance of 300–6000 Hz. | |
| | Decodes as well as or better than threshold-crossing rate online. In a low-SNR example, correlation with firing rate was 0.62 vs 0.34 for −3.75 × RMS crossings. | |
| | Tolerates ~2× more noise at 80 % performance. Simulated IC power fell from 11 mW to 1.1 mW (2 kS/s vs 20 kS/s). | |

## 4. Extracellular physics and cell types

| Item | Value | Source |
|---|---|---|
| Amplitude vs distance | Spikes >60 µV come from cells within ~50 µm (~100 neurons). Spikes are detectable but not separable out to ~140 µm (~1,000 neurons). **[partially confirmed via Fig. 1 caption quotes]** | Buzsáki 2004, *Nat Neurosci* 7:446, doi:[10.1038/nn1233](https://doi.org/10.1038/nn1233) |
| Neurons per recording site | A CA1 tetrode could in theory record ~1,000 neurons, of which 60–100 are separable; about 6 per tetrode in practice | Henze et al. 2000, *J Neurophysiol* 84:390, doi:[10.1152/jn.2000.84.1.390](https://doi.org/10.1152/jn.2000.84.1.390) |
| Falloff exponent | Amplitude goes as 1/rⁿ: 1 ≤ n ≤ 2 near the soma and n ≥ 2 (toward 3) far away. Spike width increases with distance (low-pass effect). Amplitude scales with dendritic cross-section at the soma. | Pettersen & Einevoll 2008, *Biophys J* 94:784, doi:[10.1529/biophysj.107.111179](https://doi.org/10.1529/biophysj.107.111179) |
| Typical amplitudes and SNR | Range 50–800 µV. Model gives 186–205 µVpp at SNR ~8; experiments give 113 ± 13 µV at SNR 4.3 ± 1.0. | Lempka et al. 2011 (section 6) |
| Bursts | Spikes later in a burst get progressively smaller and wider. **[unconfirmed]**: no per-spike percentage found. | Harris et al. 2001, *Neuron* 32:141, doi:[10.1016/S0896-6273(01)00447-0](https://doi.org/10.1016/S0896-6273(01)00447-0) |
| Waveform width in primate M1 | Identified pyramidal-tract neurons span 0.15–0.71 ms trough-to-peak (300 Hz high-pass). Fast PTNs are as narrow as interneurons, so width alone does not identify cell type in primate M1. **[DOI unconfirmed]** | Vigneswaran, Kraskov & Lemon 2011, *J Neurosci* 31:14235, doi:10.1523/JNEUROSCI.3142-11.2011 |
| Firing rates | Narrow-spiking cells tend to have higher mean rates than broad-spiking cells in macaque motor cortex. **[unconfirmed]**: I did not verify a primary Hz value. | — |

## 5. Motor-cortex coding and decoding

| Item | Value | Source |
|---|---|---|
| Cosine tuning | 241 of 323 task-related cells (74.6 %) were directionally tuned, and ~75 % of those fit D = b₀ + c₁·cos(θ − θ₀). Activity changes start ~80 ms before EMG onset. | Georgopoulos et al. 1982, *J Neurosci* 2:1527, doi:[10.1523/JNEUROSCI.02-11-01527.1982](https://doi.org/10.1523/JNEUROSCI.02-11-01527.1982) |
| Speed term | Firing = speed term + speed × direction interaction; activity precedes movement. **[unconfirmed]**: lead time in ms not read directly. | Moran & Schwartz 1999, *J Neurophysiol* 82:2676, doi:[10.1152/jn.1999.82.5.2676](https://doi.org/10.1152/jn.1999.82.5.2676) |
| Optimal neural lead | 140 ms (pinball task) and 150 ms (pursuit), described as similar to Moran & Schwartz | Wu et al. 2006, *Neural Comput* 18:80, doi:[10.1162/089976606774841585](https://doi.org/10.1162/089976606774841585) |
| Kalman filter performance | Pinball task, 70 ms bins, correlation coefficient (x, y): 0.78/0.91 with no lag; 0.82/0.93 with a 140 ms lag; 0.84/0.93 with per-cell lags | Wu et al. 2006 |
| ReFIT-KF | Threshold crossings at −4.5 × RMS with no sorting; >99 % success; time to target 710 ms (arm 519 ms); ~1.5 bit/s Fitts throughput | Gilja et al. 2012 |
| Channel count | R² rises with neuron count; "typically, more than 30 randomly sampled neurons were required for an acceptable level of prediction" | Carmena et al. 2003, *PLoS Biol* 1:e42, doi:[10.1371/journal.pbio.0000042](https://doi.org/10.1371/journal.pbio.0000042) |
| Beta | Motor-cortex beta ~20 Hz (band 15–30 Hz), coherent with muscle, strongest during steady hold and abolished during movement. **[DOI unconfirmed]** | Baker 2007, *Curr Opin Neurobiol* 17:649, doi:10.1016/j.conb.2008.01.007 |

## 6. Noise, artifacts and chronic effects

| Item | Value | Source |
|---|---|---|
| Thermal noise | ~6.2 µV SD over 450–5000 Hz (6.32 µV for a 177 µm² site, 6.18 µV for 1250 µm²). Johnson noise √(4kTRΔf) at R = 500 kΩ, 310 K and 4.55 kHz bandwidth also gives 6.2 µV **[derived]**. Use the real part of the impedance, not \|Z\|. | Lempka et al. 2011, *J Neural Eng* 8:045006, doi:[10.1088/1741-2560/8/4/045006](https://doi.org/10.1088/1741-2560/8/4/045006) |
| Biological noise | ~10.2 µV, larger than thermal noise; falls ~60 % when background firing drops from 20 to 5 Hz. Total noise 11.7–12.1 µV. | Lempka et al. 2011 |
| Bandwidth effect | 100 Hz–10 kHz instead of 450–5000 Hz: +35 % thermal noise, +25 % spike amplitude | Lempka et al. 2011 |
| Micromotion (anaesthetized rat) | ~10–30 µm from respiration, ~2–4 µm from vascular pulsation; the dura reduces the respiratory part. Frequencies follow breathing and heart rate; the abstract gives no Hz values. | Gilletti & Muthuswamy 2006, *J Neural Eng* 3:189, doi:[10.1088/1741-2560/3/3/001](https://doi.org/10.1088/1741-2560/3/3/001) |
| Within-day instability | 84 % of units showed significant within-day firing-rate change; ~15 % of that is attributable to recording causes (amplitude, noise) and ~85 % appears physiological; this biases the decoder | Perge et al. 2013, *J Neural Eng* 10:036004, doi:[10.1088/1741-2560/10/3/036004](https://doi.org/10.1088/1741-2560/10/3/036004) |
| Long-term amplitude | Largest-unit peak-to-peak amplitude fell ~2.4 % per month (4 arrays, 3.6–31.7 months). **[secondary: cited via Barrese 2016]** | Chestek et al. 2011, *J Neural Eng* 8:045005, doi:[10.1088/1741-2560/8/4/045005](https://doi.org/10.1088/1741-2560/8/4/045005) |
| Array failure | 78 Utah arrays in 27 monkeys. Mean failure at 332 days, median 133 days. 48 % acute mechanical failures (83 % of those at the connector), 24 % biological (meningeal encapsulation lifting the array, 14.5 %). A slow impedance fall together with signal decline indicates insulation failure. | Barrese et al. 2013, *J Neural Eng* 10:066014, doi:[10.1088/1741-2560/10/6/066014](https://doi.org/10.1088/1741-2560/10/6/066014) |
| Common-average reference | Noise >30 % lower than with a bone-screw or single-site reference; ~60 % more discernible units | Ludwig et al. 2009, *J Neurophysiol* 101:1679, doi:[10.1152/jn.90989.2008](https://doi.org/10.1152/jn.90989.2008) |

## 7. Thermal, power and radio limits

| Item | Value | Source |
|---|---|---|
| Heating through a Utah array | Temperature rise is linear at 0.029 °C per mW, so ~34 mW gives 1 °C **[derived]** | Kim, Tathireddy, Normann & Solzbacher 2007, *IEEE TNSRE* 15:493, doi:[10.1109/TNSRE.2007.908429](https://doi.org/10.1109/TNSRE.2007.908429) |
| Heat-flux limit | Commonly cited: 1 °C or 80 mW/cm² of exposed tissue (a Utah-group paper citing earlier work). Borton 2013 assumed 1 °C per 20 mW/cm² and estimated 0.26 °C for 100 mW over 23 cm². **[unconfirmed]**: the "40 mW/cm²" figure attributed to Wolf 2008 was not verified. | Wolf PD 2008, in *Indwelling Neural Implants* (CRC), ch. 3, [NBK3932](https://www.ncbi.nlm.nih.gov/books/NBK3932/); Borton 2013 |
| iCE40 UP5K | 5,280 LUT4+FF; 30 × 4 kbit EBR; 4 × 256 kbit SPRAM; 8 DSP blocks (16×16 multiply, 32-bit accumulate). Standby core current 75 µA typ (1.2 V, 25 °C, blank design). Dynamic power is not tabulated; the datasheet points to the Power Calculator. Internal oscillators: HFOSC 48 MHz ±10 % (too inaccurate for a UART), LFOSC 10 kHz. | Lattice, [iCE40 UltraPlus datasheet FPGA-DS-02008 v2.0](https://pages.hmc.edu/brake/class/e155/fa23/assets/doc/FPGA-DS-02008-2-0-iCE40-UltraPlus-Family-Data-Sheet.pdf) |
| BLE throughput, ideal link (GATT notifications) | Default 23 B MTU: 192 kbit/s (1M PHY), 256 kbit/s (2M PHY). 247 B MTU with data-length extension: **702.8 kbit/s (1M PHY), 1,327.5 kbit/s (2M PHY)**. Link-layer ceiling 803 / 1,447 kbit/s. | Nordic, [S140 SoftDevice spec: BLE data throughput](https://docs.nordicsemi.com/r/bundle/sds_s140/page/sds/s1xx/ble_data_throughput/ble_data_throughput.html) |

---

## Recommended changes for FPGAXON

### Simulator (`sim/fpgaxon_sim/config.py` and models)

1. **Noise floor.**
   - Raise `thermal_uv` from 3 to **6** µV. Lempka 2011 gives ~6.2 µV thermal noise over 450–5000 Hz for a few-hundred-kΩ site, and the Johnson formula agrees.
   - Raise `hash_uv` from 6 to **10** µV. Lempka gives ~10 µV of biological noise, for ~12 µV total in the spike band.
   - Add the amplifier's own **2.4 µVrms** (Intan) in quadrature.
   - Check: the spike-band RMS should land at about 6.5–12 µV, the range measured by Simeral 2021 and Lempka 2011.
2. **Amplitude vs distance.**
   - Replace `350/(1+(r/35)^2)` with `A0/(1+(r/r0)^n)` and fix the model at two anchors: ~60 µV at 50 µm and about threshold (~4.5 × 12 µV ≈ 55 µV peak) near 100–140 µm (Buzsáki 2004).
   - Use n = 2 near the soma and n = 3 far away (Pettersen & Einevoll 2008).
   - Draw A0 per neuron (log-normal) so peak amplitudes span 50–800 µV (Lempka 2011).
   - Add **distance-dependent widening**: a first-order low-pass whose cutoff falls with r (Pettersen & Einevoll 2008). The exact coefficients are not published in the abstract, so treat them as tunable.
3. **Waveforms.** Give RS cells 0.4–0.7 ms and FS cells 0.15–0.35 ms trough-to-peak (Vigneswaran 2011 range 0.15–0.71 ms). Also make a few pyramidal cells narrow, because fast PTNs are as narrow as interneurons.
4. **Bursts.** For L5 bursts, shrink amplitude and widen each successive spike within a burst (Harris 2001). Make the per-spike factor a parameter (for example 0.85), and document that it is a placeholder.
5. **Tuning lag.** Make activity lead velocity by **100–150 ms**, for example 120 ms by default (Wu 2006: optimal 140/150 ms; Georgopoulos 1982: ~80 ms before EMG). The decoder must then include lag or history.
6. **Beta.** Use a centre frequency of about 20 Hz (band 15–30 Hz), strongest during hold and suppressed during movement (Baker 2007).
7. **Micromotion.** Modulate the tip-to-neuron distance r(t) with a respiratory term (10–30 µm in rat, 0.2–0.3 Hz in primate or human) and a cardiac term (2–4 µm at ~1–1.5 Hz). The amplitudes come from Gilletti & Muthuswamy 2006. The primate frequencies are ordinary physiology and are not taken from that paper.
8. **Drift and chronic decline.**
   - Add slow within-session firing-rate drift: Perge 2013 found 84 % of units changing within a day.
   - Add an amplitude-decline option of −2.4 %/month (Chestek 2011) for "aged implant" runs.
   - Add a lost-electrode scenario, modelled on Neuralink PRIME thread retraction (Barrese 2013).
9. **Decoder.**
   - Add a Kalman filter with 50–70 ms bins and a 100–150 ms lag (Wu 2006; Gilja 2012), alongside ridge regression.
   - Add **spike-band power** as a feature (Nason 2020).
   - Report channel-dropping curves, since >30 neurons are needed for acceptable prediction (Carmena 2003). 16 channels is expected to be marginal.

### Hardware (RTL)

10. **Fix the SPI pipeline depth for the Intan RHD2000.**
    - The current `afe_spi_master` assumes the result of the previous command. The RHD2000 returns it **two commands later**, so tag each received word with the channel from command n − 2.
    - Use CONVERT = `{2'b00, ch[5:0], 7'b0, H}`.
    - Keep CS high for at least 154 ns between words (≥2 cycles at 12 MHz). SCLK can go up to 25 MHz. Use CPOL = 0, CPHA = 0.
11. **Init FSM.** Implement the datasheet sequence:
    1. 2 × `READ(63)`.
    2. Registers 0–17 (cutoffs and bias values above).
    3. **Register 4 = 0xC0 | DSP bits**. That is twoscomp = 1, so samples arrive signed and the RTL needs no offset-binary conversion. Weak MISO = 1 with a single chip.
    4. Wait at least 100 µs.
    5. `CALIBRATE` (0x5500), then 9 dummy commands.
    6. Discard the first 2 results of the CONVERT loop.
    7. For the 16-channel RHD2216 at 20 kS/s with 3 auxiliary slots (380 kS/s total), set Reg1 buffer bias = 3 and Reg2 MUX bias = 16.
    8. Optionally enable DSP offset removal with N = 11 (1.55 Hz at 20 kS/s): Register 4 = 0xDB.
12. **Frame budget.** 16 CONVERTs plus 3 auxiliary slots is 19 × 35 = 665 cycles, more than the 600 available at 12 MHz per 20 kS/s frame. Either run SCLK faster (25 MHz is allowed), raise the system clock (timing closes at 28 MHz), or keep exactly 16 slots per frame with no auxiliary slots.
13. **Noise estimator.** Replace mean-|x| with a **median tracker**: `est += step if |hp| > est else −step`, which converges to median|hp|. Set the threshold to **6.67 × median ≈ 4.5σ**, i.e. thr_mult = 107/16 for the median, versus the current 90/16 for the mean (Quiroga 2004). This is the robust-estimator item already on the roadmap. Make the multiplier a run-time register covering at least −3 to −6 σ, since the optimum depends on SNR and bandwidth (Even-Chen 2020).
14. **Common-average reference.** Subtract `sum(16 ch) >>> 4` from every channel before the high-pass; with 16 channels this is a single shift. Expected benefit is >30 % less noise and ~60 % more units (Ludwig 2009). It costs one frame of buffering, or one frame of latency using the previous frame's mean.
15. **Low-bandwidth features for the radio.** Add two outputs:
    - A per-channel 1 ms threshold-crossing bit (Even-Chen 2020): 16 ch × 1 kbit/s = **16 kbit/s**.
    - **Spike-band power** in 50 ms bins: sum of |x| in 300–1000 Hz (Nason 2020). That is 16 ch × 20 Hz × 16 bit = **5.1 kbit/s**.

    Either fits easily in BLE and survives electrode drift better than single-unit events (Nason 2020; Neuralink PRIME).
16. **Bandwidth.** The current 205 Hz second-order high-pass is close to BrainGate's 250 Hz (Gilja 2012).
    - Add a ~3 kHz low-pass to the spike path. Even-Chen 2020 shows ~0.5–3 kHz loses no decoding performance, and it cuts noise.
    - This would also allow fs = 10 kS/s (≥3 × the upper cutoff). Halving fs saves about 0.4 mA of AFE ADC/MUX current, and an upper cutoff of 3 kHz instead of 7.5 kHz saves another ~0.55 mA (Intan power formulas) **[derived]**.
17. **LFP rate.** LFP is about 87 % of the uplink. Drop it to 500 Hz and 12 bit (Neuropixels LFP is 0.5–500 Hz), or send it only on demand.
18. **Radio.** 330 kbit/s exceeds BLE's default 23 B MTU throughput (192 kbit/s). It needs a 247 B MTU with data-length extension: 703 kbit/s on 1M PHY, 1.33 Mbit/s on 2M PHY, ideal (Nordic). Budget at most 50 % of those for real links.
19. **Power and heat budget.**
    - AFE estimate for RHD2216, 16 ch, fH = 7.5 kHz, 380 kS/s, CMOS signalling: 200 + 912 + 510 + 813 µA ≈ 2.4 mA, i.e. ~**8 mW** at 3.3 V **[derived from datasheet]**. With fH = 3 kHz at 190 kS/s it is about 1.5 mA, ~4.9 mW.
    - The iCE40 core in standby is 75 µA at 1.2 V; get dynamic power from the Lattice Power Calculator.
    - Keep total dissipation in tissue well below ~34 mW, the ~1 °C point through a Utah array (Kim 2007).
    - Use an external crystal for the UART and BLE timing, not HFOSC (±10 %).
