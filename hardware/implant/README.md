# Implant board

KiCad 10 project for the electronics inside the 23 mm titanium can: a 21.5 mm round, 6-layer board (0.8 mm, 0.09 mm track/space, 0.35/0.15 mm vias).

| | |
|---|---|
| ![Top](images/pcb_top.png) | ![Bottom](images/pcb_bottom.png) |
| top: Intan RHD2216, iCE40UP5K, lead pads, 12 MHz oscillator | bottom: nRF52832, crystal, antenna, charger, LDOs, battery/coil and SWD pads |

The parts list and the netlist are in [design.py](design.py), the single source for both files:

- `gen_sch.py` writes the schematic (`fpgaxon_implant.kicad_sch`, PDF in `fpgaxon_implant_schematic.pdf`), the project library (RHD2216 symbol, the charger with its exposed pad, lead / battery / pogo footprints) and the project file with the design rules.
- `gen_pcb.py` builds `fpgaxon_implant.kicad_pcb` with KiCad's Python API. It takes each pad's net from KiCad's netlist export of the schematic, the same way "Update PCB from Schematic" does. It pins the large parts and places every other part next to the pin it serves, on the side given in design.py, without overlaps. It also adds the GND planes on In1 and In4 and an antenna keep-out.

`make pcb` runs both and then ERC and DRC. Current state: ERC 0 violations, schematic parity 0, DRC 0 errors. The 188 unconnected items are the unrouted ratsnest, and the GND planes report isolated copper until vias exist.

## Not done yet

- **Routing.** Nothing is routed yet. For an autorouter, export the Specctra DSN, route with Freerouting and import the SES: `File > Export > Specctra DSN` and `File > Import > Specctra Session` in KiCad's PCB editor.
- **Values to verify** against the vendors' current hardware guidelines (marked "verify" in design.py):
  - the nRF52832 DC/DC inductors and RF matching (Nordic reference layout)
  - the iCE40 VCCPLL filter (Lattice)
  - the RHD2216's unused LVDS minus inputs in CMOS mode (Intan)
- **Antenna.** It sits under the can's ceramic window. Its keep-out stops ground pours and vias underneath on all layers. It still needs tuning on the bench.
- **Assembly.** This needs a fab that can do fine-pitch HDI.
  - The QFN-56 and QFN-48 parts are 0.5 and 0.4 mm pitch.
  - The passives are 0201.
  - The board carries no silkscreen, so the silk checks are off in the project.

## Pin assignment

The FPGA keeps the iCEBreaker pins from `syn/icebreaker.pcf`: clock 35, AFE SPI 4/2/47/45, UART 9/6, reset 10. So the same bitstream runs on the bench board and on the implant. The nRF52 loads the FPGA over its SPI configuration pins (CRESET_B, CDONE, SPI_SS/SCK/SI/SO), which means there is no configuration flash and the bitstream can be updated over BLE.
