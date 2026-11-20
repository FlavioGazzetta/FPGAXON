"""FPGAXON implant board: parts and netlist, the single source for the schematic
(gen_sch.py) and the PCB (gen_pcb.py).

Round 21.5 mm board, 6 layers, inside the 23 mm titanium can:
  * U1 Intan RHD2132: 32 unipolar amplifiers (16 used) + 16-bit ADC, CMOS SPI
    (LVDS_en low), one shared reference input. Datasheet: VDD 3.2-3.6 V, ADC_ref 10 nF, auxin tied to VDD when
    unused, VESD to GND, elec_test open (on-chip impedance test), centre pad to GND.
  * U2 Lattice iCE40UP5K-SG48: the recording core (rtl/), pins in syn/implant.pcf,
    chosen so the AFE, nRF52 and FPGA connections do not cross. Configured as SPI slave by the nRF52 (no flash: the bitstream lives
    in the nRF52's flash and can be updated over BLE).
  * U3 Nordic nRF52832-QFAA: BLE radio, FPGA configuration, battery monitor.
    DC/DC on (10 uH + 15 nH), 32 MHz crystal, LFCLK from the internal RC.
  * Power: coil -> BAT54SDW bridge -> 5.6 V clamp -> MCP73831 charger (68 k:
    ~15 mA, about 1C for the ~13 mAh cell) -> Li-ion cell -> TLV71333 3.3 V and
    TLV71312 1.2 V LDOs; ferrite-filtered 3V3A for the AFE.
  * U7 SiT8008 12 MHz MEMS oscillator (OE from the nRF52, off when idle).
  * J1 18-pad lead (16 electrodes, reference, tissue ground), J2 battery + coil,
    J3 SWD / power test pads for programming before the can is sealed.

Values marked (verify) follow the vendors' reference designs and need checking
against their latest hardware guidelines before fabrication.
"""

# (ref, lib_id, value, footprint, {pin: net}); unlisted pins are no-connects
PARTS = []


def part(ref, lib_id, value, fp, pins, desc=""):
    PARTS.append(dict(ref=ref, lib_id=lib_id, value=value, fp=fp, pins=pins, desc=desc))


R0201 = "Resistor_SMD:R_0201_0603Metric"
C0201 = "Capacitor_SMD:C_0201_0603Metric"
C0402 = "Capacitor_SMD:C_0402_1005Metric"


def cap(ref, val, a, b="GND", fp=C0201):
    part(ref, "Device:C_Small", val, fp, {"1": a, "2": b})


def res(ref, val, a, b):
    part(ref, "Device:R_Small", val, R0201, {"1": a, "2": b})


# ---------------------------------------------------------------- AFE
# RHD2132: 32 unipolar amplifiers with one shared reference (ref_elec), the usual
# choice for an array with a common reference. The 16 electrodes use amplifiers
# 8..23, whose pins (1, 56..43, 42) face the lead; the other 16 are powered down
# by the FPGA (rtl/afe CH_BASE = 8, bitstream from syn/implant.pcf).
def rhd2132_in_pin(k):
    return 9 - k if k <= 8 else 65 - k


CH_BASE = 8
rhd = {"13": "3V3A", "26": "3V3A", "31": "3V3A",
       "11": "GND", "12": "GND", "17": "GND", "29": "GND", "57": "GND",
       "14": "3V3A", "15": "3V3A", "16": "3V3A",          # auxin1..3 unused -> VDD
       "19": "AFE_CS_N", "21": "AFE_SCLK", "23": "AFE_MOSI", "25": "AFE_MISO",
       "28": "ADC_REF", "30": "GND", "32": "GND",          # LVDS_en low, VESD to GND
       "10": "REF"}                                        # ref_elec
for ch in range(16):
    rhd[str(rhd2132_in_pin(CH_BASE + ch))] = f"E{ch}"
part("U1", "fpgaxon:RHD2132", "RHD2132", "Package_DFN_QFN:QFN-56-1EP_8x8mm_P0.5mm_EP5.6x5.6mm", rhd,
     "Intan 32-ch amplifier + ADC, 16 used")
for i, p in enumerate(("13", "26", "31")):
    cap(f"C{1 + i}", "100n", "3V3A")
cap("C4", "1u", "3V3A", fp=C0402)
cap("C5", "10n", "ADC_REF")
part("FB1", "Device:FerriteBead_Small", "600R@100MHz", "Inductor_SMD:L_0402_1005Metric", {"1": "3V3", "2": "3V3A"})

# ---------------------------------------------------------------- FPGA
fpga = {"1": "3V3", "33": "3V3", "22": "3V3", "24": "3V3",       # VCCIO_2, VCCIO_0, SPI_VCCIO1, VPP_2V5
        "5": "1V2", "30": "1V2", "29": "1V2PLL", "49": "GND",
        "35": "CLK12", "12": "AFE_CS_N", "11": "AFE_SCLK", "10": "AFE_MOSI", "9": "AFE_MISO",
        "2": "UART_F2N", "3": "UART_N2F", "4": "FPGA_RST_N",          # syn/implant.pcf
        "7": "CDONE", "8": "CRESET_N",
        "14": "CFG_MISO", "15": "CFG_SCK", "16": "CFG_SS_N", "17": "CFG_MOSI"}
part("U2", "FPGA_Lattice:ICE40UP5K-SG48ITR", "ICE40UP5K-SG48", "Package_DFN_QFN:QFN-48-1EP_7x7mm_P0.5mm_EP5.6x5.6mm",
     fpga, "recording core")
cap("C6", "100n", "1V2")
cap("C7", "100n", "1V2")
cap("C8", "1u", "1V2", fp=C0402)
cap("C9", "100n", "3V3")
cap("C10", "100n", "3V3")
cap("C11", "100n", "3V3")
cap("C12", "100n", "3V3")
res("R1", "100", "1V2", "1V2PLL")                               # VCCPLL filter (verify)
cap("C13", "1u", "1V2PLL", fp=C0402)
cap("C14", "100n", "1V2PLL")
res("R2", "10k", "CRESET_N", "3V3")
res("R3", "10k", "CDONE", "3V3")
part("U7", "Oscillator:SiT8008xx-1x-xxE", "12MHz", "Oscillator:Oscillator_SMD_SiT_PQFN-4Pin_2.5x2.0mm",
     {"1": "OSC_OE", "2": "GND", "3": "CLK12", "4": "3V3"}, "12 MHz MEMS oscillator")
cap("C15", "100n", "3V3")

# ---------------------------------------------------------------- BLE SoC
nrf = {"13": "3V3", "36": "3V3", "48": "3V3", "31": "GND", "45": "GND", "49": "GND",
       "1": "DEC1", "33": "DEC3", "46": "DEC4", "47": "DCC",
       "34": "XC1", "35": "XC2", "30": "ANT",
       "4": "VSENSE", "5": "CHG_STAT", "14": "UART_N2F", "15": "UART_F2N", "16": "FPGA_RST_N",
       "21": "OSC_OE", "37": "CFG_MOSI", "38": "CFG_SS_N", "39": "CFG_SCK", "40": "CFG_MISO",
       "41": "CRESET_N", "42": "CDONE", "24": "NRST", "25": "SWDCLK", "26": "SWDIO"}
# nRF52 GPIOs chosen under the FPGA pins they talk to (P0.11-13 UART/reset,
# P0.25-30 configuration SPI, CRESET, CDONE, P0.18 oscillator enable)
part("U3", "MCU_Nordic:nRF52832-QFxx", "nRF52832-QFAA", "Package_DFN_QFN:QFN-48-1EP_6x6mm_P0.4mm_EP4.6x4.6mm",
     nrf, "BLE uplink, FPGA configuration")
cap("C16", "100n", "3V3")
cap("C17", "100n", "3V3")
cap("C18", "4.7u", "3V3", fp=C0402)
cap("C19", "100n", "DEC1")
cap("C20", "100p", "DEC3")
cap("C21", "1u", "DEC4", fp=C0402)
part("L1", "Device:L_Small", "10uH", "Inductor_SMD:L_0603_1608Metric", {"1": "DCC", "2": "DCC_L"}, "DC/DC (verify)")
part("L2", "Device:L_Small", "15nH", "Inductor_SMD:L_0201_0603Metric", {"1": "DCC_L", "2": "DEC4"}, "DC/DC (verify)")
part("Y1", "Device:Crystal_GND24_Small", "32MHz", "Crystal:Crystal_SMD_2016-4Pin_2.0x1.6mm",
     {"1": "XC1", "3": "XC2", "2": "GND", "4": "GND"})
cap("C22", "12p", "XC1")
cap("C23", "12p", "XC2")
part("L3", "Device:L_Small", "3.9nH", "Inductor_SMD:L_0201_0603Metric", {"1": "ANT", "2": "RF"}, "RF match (verify)")
cap("C24", "0.8p", "ANT")
cap("C25", "1.0p", "RF")
part("AE1", "Device:Antenna_Chip", "2450AT18A100", "RF_Antenna:Johanson_2450AT18x100", {"1": "RF"},
     "2.4 GHz chip antenna, under the ceramic window")
res("R4", "4.7M", "VBAT", "VSENSE")
res("R5", "4.7M", "VSENSE", "GND")
cap("C26", "100n", "VSENSE")
res("R6", "100k", "CHG_STAT", "3V3")

# ---------------------------------------------------------------- power
part("D1", "Diode:BAT54SDW", "BAT54SDW", "Package_TO_SOT_SMD:SOT-363_SC-70-6",
     {"3": "COIL_A", "6": "COIL_B", "2": "VRECT", "5": "VRECT", "1": "GND", "4": "GND"}, "coil rectifier bridge")
part("D2", "Device:D_Zener_Small", "5.6V", "Diode_SMD:D_SOD-923", {"1": "VRECT", "2": "GND"}, "input clamp")
cap("C27", "4.7u", "VRECT", fp=C0402)
part("U4", "fpgaxon:MCP73831-2-MC_EP", "MCP73831", "Package_DFN_QFN:DFN-8-1EP_3x2mm_P0.5mm_EP1.7x1.4mm",
     {"1": "VRECT", "2": "VRECT", "3": "VBAT", "4": "VBAT", "5": "CHG_STAT", "6": "GND", "8": "PROG", "9": "GND"},
     "Li-ion charger")
res("R7", "68k", "PROG", "GND")
cap("C28", "4.7u", "VBAT", fp=C0402)
part("U5", "Regulator_Linear:TLV71333PDBV", "TLV71333", "Package_TO_SOT_SMD:SOT-23-5",
     {"1": "VBAT", "2": "GND", "3": "VBAT", "5": "3V3"}, "3.3 V LDO")
cap("C29", "1u", "VBAT", fp=C0402)
cap("C30", "1u", "3V3", fp=C0402)
part("U6", "Regulator_Linear:TLV71312PDBV", "TLV71312", "Package_TO_SOT_SMD:SOT-23-5",
     {"1": "3V3", "2": "GND", "3": "3V3", "5": "1V2"}, "1.2 V LDO for the FPGA core")
cap("C31", "1u", "1V2", fp=C0402)

# ---------------------------------------------------------------- connections to the outside
lead = {str(i + 1): f"E{i}" for i in range(16)}
lead.update({"17": "REF", "18": "GND"})
part("J1", "Connector_Generic:Conn_01x18", "Lead", "fpgaxon:Lead_18_P0.5mm", lead,
     "polyimide lead to the electrode array")
part("J2", "Connector_Generic:Conn_01x04", "Battery/Coil", "fpgaxon:Pads_4_1.0mm",
     {"1": "VBAT", "2": "GND", "3": "COIL_A", "4": "COIL_B"}, "Li-ion cell and charging coil")
part("J3", "Connector_Generic:Conn_01x05", "SWD", "fpgaxon:Pogo_5_D0.8mm",
     {"1": "3V3", "2": "SWDIO", "3": "SWDCLK", "4": "NRST", "5": "GND"}, "programming before sealing")

POWER_NETS = {"GND", "3V3", "3V3A", "1V2", "1V2PLL", "VBAT", "VRECT"}
FLAG_NETS = {"GND", "3V3A", "VRECT"}

# fixed placement, mm from the centre (x right, y up), side, rotation; the
# remaining parts are placed by gen_pcb.py next to the pins they serve, on AUTO_SIDE
PLACE = {
    "U1": (-4.2, 0.0, "F", 0), "U2": (4.6, -0.6, "F", 0), "J1": (-2.2, 7.0, "F", 0),
    "U3": (1.2, 0.8, "B", 0),
    "J2": (-8.8, 0.0, "B", 90), "J3": (-1.6, 8.4, "B", 0),
    # radio: match at the ANT pin (30), then a surface 50 ohm line to the antenna at the
    # edge, in a corner that is free of copper on every layer
    "L3": (5.65, 1.0, "B", 0), "C24": (5.65, 1.9, "B", 0), "C25": (5.65, 3.9, "B", 0), "AE1": (4.9, 6.0, "B", 0),
    "Y1": (6.25, -1.0, "B", 90),                      # crystal against XC1/XC2 (pins 34, 35)
    "L1": (-0.6, -4.4, "B", 90), "L2": (0.6, -3.65, "B", 90),   # DC/DC inductors under DCC/DEC4 (47, 46)
    "C5": (-1.0, -5.5, "F", 90),                     # ADC reference capacitor at pin 28
    "C22": (8.35, -0.3, "B", 0), "C23": (5.7, -3.3, "B", 90),   # crystal load capacitors at its pads
    "C21": (2.0, -3.4, "B", 0),                     # DC/DC output capacitor at L2
}
# supplies that are copper pours instead of tracks: layer, and the area (x1, y1, x2, y2)
# or None for the whole board. Each pad gets one via to its pour.
PLANES = {"3V3": ("In3.Cu", None),
          "1V2": ("In2.Cu", (0.8, -8.5, 11.0, 5.6))}   # under the FPGA, its regulator and decoupling
ANT_KEEP = (2.9, 4.75, 7.4, 11.5)                     # x1, y1, x2, y2: no copper pours, vias or foreign tracks
# nets routed first, on the surface only (no vias), with their track width (mm).
# RF: 0.18 mm is about 50 ohm over the ground plane 0.1 mm below (check with the fab's stack-up)
SURFACE = {"ANT": 0.10, "RF": 0.18, "XC1": 0.09, "XC2": 0.09, "DCC": 0.10, "DCC_L": 0.15, "DEC4": 0.10,
           "ADC_REF": 0.10}
# the FPGA's right-hand pins (core and PLL supply) sit near the board edge with no room
# beside them on top, so their decoupling goes on the bottom, right underneath
TOP = {"C1", "C2", "C3", "C4", "C5", "FB1", "C6", "C9", "C10", "C11", "C12",
       "R2", "R3", "U6", "C31"}
AUTO_SIDE = {p["ref"]: ("F" if p["ref"] in TOP else "B") for p in PARTS if p["ref"] not in PLACE}
BOARD_D = 21.5

# the pin each automatically placed part should sit next to
NEAR = {
    "C1": ("U1", "13"), "C2": ("U1", "26"), "C3": ("U1", "31"), "C4": ("U1", "26"), "C5": ("U1", "28"),
    "FB1": ("U1", "31"),
    "C6": ("U2", "5"), "C7": ("U2", "30"), "C8": ("U2", "30"), "C9": ("U2", "1"), "C10": ("U2", "33"),
    "C11": ("U2", "22"), "C12": ("U2", "24"), "R1": ("U2", "29"), "C13": ("U2", "29"), "C14": ("U2", "29"),
    "R2": ("U2", "8"), "R3": ("U2", "7"), "U7": ("U2", "35"), "C15": ("U7", "4"),
    "C16": ("U3", "13"), "C17": ("U3", "36"), "C18": ("U3", "48"), "C19": ("U3", "1"), "C20": ("U3", "33"),
    "C21": ("U3", "46"), "L1": ("U3", "47"), "L2": ("U3", "46"), "Y1": ("U3", "34"), "C22": ("Y1", "1"),
    "C23": ("Y1", "3"), "L3": ("U3", "30"), "C24": ("U3", "30"), "C25": ("AE1", "1"),
    "R4": ("U3", "4"), "R5": ("U3", "4"), "C26": ("U3", "4"), "R6": ("U3", "5"),
    "D1": ("J2", "3"), "D2": ("D1", "2"), "C27": ("D1", "2"), "U4": ("D1", "2"), "R7": ("U4", "8"),
    "C28": ("U4", "3"), "U5": ("U4", "3"), "C29": ("U5", "1"), "C30": ("U5", "5"), "U6": ("U2", "5"),
    "C31": ("U6", "5"),
}
RF_PARTS = {"L3", "C24", "C25", "AE1"}
# clear ring (mm) kept around fine-pitch parts so their pins can fan out
ESCAPE = {"U1": 0.5, "U2": 0.5, "U3": 0.6, "U4": 0.4, "Y1": 0.3}
