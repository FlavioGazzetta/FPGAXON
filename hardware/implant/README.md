# Implant board

KiCad 10 project for the electronics inside the 23 mm titanium can: a 21.5 mm round, 6-layer HDI board (0.8 mm). The layers are:

- F, In2, In3 and B for signals
- In1 and In4 as ground planes

Rules: 0.09 mm track and space. Blind and buried vias are 0.3/0.15 mm and span only the signal layers they join. Ground pads have 0.25/0.1 mm microvias in the pad, down to the adjacent plane. 24 through vias stitch the two planes together.

| | |
|---|---|
| ![Top](images/pcb_top.png) | ![Bottom](images/pcb_bottom.png) |
| top: Intan RHD2132, iCE40UP5K, 1.2 V LDO, lead pads | bottom: nRF52832, crystal, 12 MHz oscillator, antenna and its feed, charger, 3.3 V LDO, battery/coil and SWD pads |

The parts list and the netlist are in [design.py](design.py), the single source for both files:

- `export_3d.py` exports the routed board as a 3D model (`make pcb3d`, `out/pcb3d/implant.glb`) for the Blender scene. Five packages are missing from the distribution's 3D library, so it uses the library model with the same body for each.
- `gen_sch.py` writes the schematic (`fpgaxon_implant.kicad_sch`, PDF in `fpgaxon_implant_schematic.pdf`), the project library (RHD2132 symbol, the charger with its exposed pad, lead / battery / pogo footprints) and the project file with the design rules.
- `gen_route.py` routes the board with its own grid router (A* on a 0.05 mm grid with clearance by dilation).
  - It uses layer-pair vias, puts ground microvias in the pads, and rips up and reroutes failed nets.
  - Every path is straightened before it is committed: any stretch that fits as one straight run plus one 45° run is replaced by that, which removes staircase jogs without adding length.
  - The 3.3 V and 1.2 V supplies are not routed as tracks (`PLANES` in design.py). 3.3 V is a pour over all of In3, and 1.2 V is a pour on In2 under the FPGA. Each of their pads gets one via straight to its pour, and other nets pay extra to cross a pour, so it stays whole.
- `route_check.sh` routes 8 seeds in parallel and, among those KiCad's DRC passes, keeps the one with the least track and the fewest bends.
- `route_stats.py` prints track length, bends and vias (`-v` lists the worst nets).
- `gen_pcb.py` builds `fpgaxon_implant.kicad_pcb` with KiCad's Python API. It takes each pad's net from KiCad's netlist export of the schematic, the same way "Update PCB from Schematic" does. It pins the large parts and places every other part next to the pin it serves, on the side given in design.py, without overlaps. It also adds the GND planes on In1 and In4 and an antenna keep-out.

`make pcb` runs all of them and then ERC and DRC.

## Routing quality

| | Before straightening and the supply plane | Now |
|---|---|---|
| Track length | 361 mm | 254 mm |
| Bends | 489 (8.7 per net) | 151 (2.8 per net) |
| Signal and power vias | 83 | 84 |

The via count barely changed: each 3.3 V and 1.2 V pad now has its own via to its pour (33 in total), in place of about 105 mm of track. The numbers move a little from run to run, because the router is not exactly repeatable.

The track is within a few percent of the straight-line minimum for the placement, so further gains have to come from placement, not from routing.

## Critical nets

These nets are listed in `SURFACE` in design.py. Their parts are pinned next to the pins they serve, and the router does them first, on the outer layer only, with no vias.

| Net | Routed |
|---|---|
| Antenna pin to matching parts | 1.7 mm |
| Antenna feed (0.18 mm wide, about 50 Ω over the plane 0.1 mm below; confirm with the fab's stack-up) | 4.1 mm |
| 32 MHz crystal | 3.0 and 1.9 mm |
| nRF52 DC/DC (switch node, between inductors, output) | 0.8, 1.0 and 1.6 mm |
| ADC reference capacitor | 0.7 mm |

The antenna sits at the board edge in a corner with no copper on any layer. Nothing but its feed may run there, and no via may touch the area.

Power and shielding:
- 3.3 V and 1.2 V are copper pours (In3 and part of In2), with no tracks.
- F and B carry ground pours around the routing.
- The FPGA's core and PLL decoupling sits on the bottom, under its pins.

## Not done yet

- **Values to verify** against the vendors' current hardware guidelines (marked "verify" in design.py):
  - the nRF52832 DC/DC inductors and RF matching (Nordic reference layout)
  - the iCE40 VCCPLL filter (Lattice)
  - the RHD2132's unused LVDS minus inputs in CMOS mode (Intan)
- **Antenna.** It sits under the can's ceramic window. Its keep-out stops ground pours and vias underneath on all layers. It still needs tuning on the bench.
- **Assembly.** This needs a fab that can do fine-pitch HDI.
  - The QFN-56 and QFN-48 parts are 0.5 and 0.4 mm pitch.
  - The passives are 0201.
  - The board carries no silkscreen, so the silk checks are off in the project.

## Design choices that made it routable

The first version could not be routed: 11 to 15 nets always failed. Three changes fixed that.

- **RHD2132 instead of RHD2216.**
  - The RHD2216's differential inputs need the shared reference electrode on all 16 minus pins, around three sides of the chip.
  - The RHD2132 has unipolar inputs and a single `ref_elec` pin, which is the usual choice for an array with one reference. The package, SPI protocol and firmware are the same.
  - The 16 electrodes use amplifiers 8 to 23, whose pins face the lead. The FPGA converts only those and powers the other 16 down (`CH_BASE = 8` in `rtl/afe/afe_spi_master.sv`).
- **Pins chosen by geometry.** The bench build keeps the iCEBreaker pins (`syn/icebreaker.pcf`). The implant has its own (`syn/implant.pcf`, built with `make synth_implant`):
  - AFE SPI on FPGA pins 12, 11, 10, 9, nesting with CS, SCLK, MOSI, MISO on the RHD2132.
  - The nRF52's configuration SPI, CRESET and CDONE on pins 37 to 42, right under the FPGA's configuration pins.
  - UART and reset on nRF52 pins 14 to 16.
- **HDI vias and escape rings.**
  - Through vias need room on all four signal layers. With parts on both sides of the board they had almost nowhere to go, so the board uses layer-pair vias instead.
  - The placer keeps a clear ring around the fine-pitch chips, so their pins can fan out.

## Pin assignment

The nRF52 loads the FPGA over its SPI configuration pins (CRESET_B, CDONE, SPI_SS/SCK/SI/SO), which means there is no configuration flash and the bitstream can be updated over BLE.
