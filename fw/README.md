# Implant firmware (nRF52832)

Zephyr application for the BLE chip on the implant board ([hardware/implant](../hardware/implant)).

## What it does

- **Configures the FPGA at boot.**
  - The bitstream from `make synth_implant` is linked into the firmware image (104 kB of the 512 kB flash).
  - It is loaded into the iCE40 over SPI with the sequence from Lattice FPGA-TN-02001 §13.2 (CRESET_B, SPI_SS, 1200 µs clear, 8 + 100 + 49 dummy clocks). This takes about 105 ms at 8 MHz.
  - A failed load (CDONE stays low) is reported in the status.
- **Relays the data.**
  - The FPGA's packet stream comes in on the UART at 1 Mbaud and is queued in an 8 kB buffer, about 300 ms of data.
  - It goes out to the host as BLE notifications on a 2M PHY with 251-byte packets.
  - If the link stalls, whole packets are dropped and counted. A packet is never spliced into its neighbour, so the host's CRC check drops at most one cut packet and resynchronises.
  - Host writes are passed to the FPGA's UART, so the threshold, CAR, sorting, replay and impedance commands work unchanged over BLE.
- **Manages power.**
  - The 12 MHz oscillator runs, and the recording core is out of reset, only while a paired host is connected, or always if the host sets "always on".
  - Otherwise the core is held in reset with its clock stopped. The FPGA keeps its configuration.
  - Recording stops below 3.40 V and resumes above 3.55 V.
- **Reports status** once a second: battery voltage, charger state, FPGA state, and byte and drop counters.
- **Keeps itself alive** with an 8 s hardware watchdog.

## BLE interface

One service, `a3c40000-5b9f-4d7e-9a61-0f8e2c4d7b10`. Every characteristic needs an authenticated, encrypted link (LE Secure Connections).

| Characteristic | UUID suffix | Use |
|---|---|---|
| uplink | `...0001` | notify: the FPGA's packet stream, in MTU-sized chunks |
| downlink | `...0002` | write: command frames for the FPGA (`sim/fpgaxon_sim/packets.py`) |
| control | `...0003` | write: `01` reconfigure the FPGA, `02 00/01` always-on off/on, `03` status now |
| status | `...0004` | read and notify: 16 bytes, see `core/status.h` |

The host side is [host/ble_link.py](../host/ble_link.py) (needs bleak: `make venv`, then run it with `.venv/bin/python`). It is also available as a receiver source: `./.venv/bin/python host/receiver.py --ble --decoder out/decoder.npz`.

**Pairing.** The implant has no display or keypad. During development it prints a passkey on its debug log, over RTT through the SWD pads, and you type that passkey into the host once; the bond is then kept on both sides. A product would need out-of-band pairing instead.

## Layout

| Path | Contents |
|---|---|
| `core/` | portable C: FPGA configuration, the relay, battery, power policy, status and control encodings |
| `tests/` | host tests of `core/`: an iCE40 model that checks every timing rule, fed the real bitstream; the relay under random overflow; the encodings |
| `app/` | Zephyr glue: pins (`app.overlay`), board layer, BLE service, main loop |

## Build and test

```bash
make fw-test   # host tests (any gcc), also part of make test
make fw        # firmware image -> out/fw/zephyr/zephyr.hex
```

`make fw` needs Zephyr v4.4.2 in `~/zephyrproject`, Zephyr SDK 1.0.1 (ARM toolchain) in `~/zephyr-sdk-1.0.1`, and `west` in `~/zephyr-venv`. The make variables `ZEPHYR_WS`, `ZEPHYR_SDK` and `WEST` override these paths. Setup:

```bash
python3 -m venv ~/zephyr-venv && ~/zephyr-venv/bin/pip install west
~/zephyr-venv/bin/west init -m https://github.com/zephyrproject-rtos/zephyr --mr v4.4.2 ~/zephyrproject
cd ~/zephyrproject && ~/zephyr-venv/bin/west config manifest.project-filter -- '-.*,+hal_nordic,+cmsis,+cmsis_6,+segger,+mbedtls,+tf-psa-crypto'
~/zephyr-venv/bin/west update --narrow -o=--depth=1
~/zephyr-venv/bin/pip install -r zephyr/scripts/requirements-base.txt
# SDK: zephyr-sdk-1.0.1_linux-x86_64_minimal.tar.xz and toolchain_gnu_linux-x86_64_arm-zephyr-eabi.tar.xz
# from https://github.com/zephyrproject-rtos/sdk-ng/releases/tag/v1.0.1, the toolchain unpacked into
# ~/zephyr-sdk-1.0.1/gnu/
```

Current build: 300 kB flash (57%), 55 kB RAM (85%), no compiler warnings. To flash it through the SWD pads with any SWD probe: `west flash -d out/fw`.

## Not done yet

- **Not run on hardware.** The core logic is tested on the host and the firmware compiles for the nRF52832, but it has not run on a chip. In particular, the BLE throughput, the real configuration timing and the ADC reading are unverified.
- **Board definition.** The build uses Nordic's nRF52 DK board with the implant's pins in `app.overlay`. A board definition of its own would be cleaner. On a DK, P0.13 and P0.18 also drive a button and an LED.
- **No over-the-air updates.** Firmware updates over BLE (MCUboot) and replacing the FPGA bitstream over BLE are not implemented.
- **No battery protection.** The board has no protection IC or fuel gauge. Below about 3.3 V the 3.3 V rail drops out, the nRF52 browns out, and nothing stops the cell from discharging further. A protection IC belongs on the next board revision.
- **RAM is 85% used.** The 8 kB relay buffer is the main user, so there is room but not much.
