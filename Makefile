PY        ?= python3
BLENDER   ?= blender
VERILATOR ?= verilator
OUT       := out
BUILD     := syn/build

CORE_RTL  := rtl/common/sat.sv rtl/common/sync_fifo.sv rtl/dsp/car.sv rtl/dsp/spike_dsp.sv rtl/dsp/sorter.sv rtl/dsp/zmeas.sv rtl/link/packetizer.sv rtl/link/cobs_enc.sv rtl/link/cmd_dec.sv rtl/top/fpgaxon_core.sv
TOP_RTL   := $(CORE_RTL) rtl/afe/afe_spi_master.sv rtl/link/uart_rx.sv rtl/link/uart_tx.sv rtl/top/fpgaxon_top.sv

VFLAGS    := -sv --timing --timescale 1ns/1ps --assert -Wno-fatal -Wno-MULTITOP

define vbuild
	@mkdir -p $(OUT)
	$(VERILATOR) --binary -j 0 $(VFLAGS) --top-module $(1) -Mdir $(OUT)/obj_$(1) -o $(1) $(2)
endef

.PHONY: all lint sim rtl check sort formal crossday check32 synth32 synth_implant top32 zcheck pcb pcb3d fw fw-test venv test spi uart cmd host top synth blender anim clean

all: lint test synth blender

lint:
	$(VERILATOR) --lint-only $(VFLAGS) --top-module fpgaxon_top $(TOP_RTL)
	yosys -q -p "read_verilog -sv $(TOP_RTL); hierarchy -top fpgaxon_top"
	@echo "lint clean (Verilator + Yosys parse)"

sim: $(OUT)/samples.hex
$(OUT)/samples.hex: $(wildcard sim/*.py sim/fpgaxon_sim/*.py)
	$(PY) sim/run_sim.py --out $(OUT)

$(OUT)/obj_tb_core/tb_core: $(CORE_RTL) tb/tb_core.sv
	$(call vbuild,tb_core,tb/tb_core.sv $(CORE_RTL))

rtl: $(OUT)/obj_tb_core/tb_core $(OUT)/samples.hex
	$(OUT)/obj_tb_core/tb_core +samples=$(OUT)/samples.hex +out=$(OUT)/rtl_out.hex $(PLUSARGS)

check: rtl
	$(PY) sim/check_rtl.py --samples $(OUT)/samples.hex --rtl $(OUT)/rtl_out.hex $(if $(findstring nocar,$(PLUSARGS)),--nocar,)

spi:
	$(call vbuild,tb_afe_spi,tb/tb_afe_spi.sv rtl/afe/afe_spi_master.sv)
	$(OUT)/obj_tb_afe_spi/tb_afe_spi
	$(VERILATOR) --binary -j 0 $(VFLAGS) --top-module tb_afe_spi -GCH_BASE=8 -Mdir $(OUT)/obj_tb_afe_spi8 -o tb_afe_spi8 tb/tb_afe_spi.sv rtl/afe/afe_spi_master.sv
	$(OUT)/obj_tb_afe_spi8/tb_afe_spi8

uart:
	$(call vbuild,tb_uart_tx,tb/tb_uart_tx.sv rtl/link/uart_tx.sv)
	$(OUT)/obj_tb_uart_tx/tb_uart_tx

cmd:
	$(call vbuild,tb_cmd,tb/tb_cmd.sv rtl/link/uart_rx.sv rtl/link/cmd_dec.sv)
	$(OUT)/obj_tb_cmd/tb_cmd

# decoder stability across days (drifted tuning, array moved 15 um) -> out/cross_day.json
crossday:
	$(PY) sim/cross_day.py --out $(OUT)/cross_day.json

# formal proofs (SymbiYosys): COBS encoder round trip, FIFO against a reference queue,
# downlink safety (no corrupted frame can change the configuration)
formal:
	cd formal && sby -f cobs.sby prove && sby -f cobs.sby cover && sby -f fifo.sby \
	  && sby -f cmd.sby cover && sby -f cmd.sby prove

# on-chip spike sorting: learn centroids, load them over the downlink, check the sorted stream
sort: rtl
	$(PY) sim/make_sorting.py --dataset $(OUT)/dataset.npz --json $(OUT)/centroids.json --hex $(OUT)/centroids.hex
	$(OUT)/obj_tb_core/tb_core +samples=$(OUT)/samples.hex +out=$(OUT)/rtl_sorted.hex +cmds=$(OUT)/centroids.hex
	$(PY) sim/check_rtl.py --samples $(OUT)/samples.hex --rtl $(OUT)/rtl_sorted.hex --centroids $(OUT)/centroids.json

# the core at 32 channels (e.g. an RHD2132 front end): 4 x 8 array, bit-exact check
check32:
	$(PY) sim/run_sim.py --cols 8 --rtl-seconds 0.6 --no-plots --out $(OUT)/ch32
	$(VERILATOR) --binary -j 0 $(VFLAGS) --top-module tb_core -GN_CH=32 -Mdir $(OUT)/obj_tb_core32 -o tb_core32 tb/tb_core.sv $(CORE_RTL)
	$(OUT)/obj_tb_core32/tb_core32 +samples=$(OUT)/ch32/samples.hex +out=$(OUT)/ch32/rtl_out.hex
	$(PY) sim/check_rtl.py --n-ch 32 --samples $(OUT)/ch32/samples.hex --rtl $(OUT)/ch32/rtl_out.hex

# full chip through its pins: replay simulated data over the UART (hardware-in-the-loop path)
TOP_FRAMES ?= 6000
top: $(OUT)/samples.hex
	$(call vbuild,tb_top,tb/tb_top.sv $(TOP_RTL))
	$(PY) host/hil.py --samples $(OUT)/samples.hex --frames $(TOP_FRAMES) --write-hex $(OUT)/downlink.hex
	$(OUT)/obj_tb_top/tb_top +in=$(OUT)/downlink.hex +out=$(OUT)/top_out.hex
	$(PY) host/hil.py --samples $(OUT)/samples.hex --frames $(TOP_FRAMES) --check $(OUT)/top_out.hex

# bitstream for the implant board: RHD2132 amplifiers 8..23, pins from syn/implant.pcf
synth_implant: $(BUILD)/implant.bin
$(BUILD)/implant.bin: $(TOP_RTL) syn/implant.pcf
	@mkdir -p $(BUILD)
	yosys -q -l $(BUILD)/yosys_implant.log -p "read_verilog -sv $(TOP_RTL); chparam -set CH_BASE 8 fpgaxon_top; synth_ice40 -dsp -top fpgaxon_top -json $(BUILD)/implant.json"
	nextpnr-ice40 --up5k --package sg48 --freq 12 --json $(BUILD)/implant.json --pcf syn/implant.pcf \
	  --asc $(BUILD)/implant.asc --log $(BUILD)/nextpnr_implant.log -q
	@grep -E "Max frequency|ICESTORM_LC|ICESTORM_RAM|ICESTORM_DSP" $(BUILD)/nextpnr_implant.log | tail -4
	icepack $(BUILD)/implant.asc $(BUILD)/implant.bin

# nRF52832 firmware: host tests of the portable core (any gcc), and the Zephyr build
# (needs the Zephyr workspace and SDK, see fw/README.md; paths overridable)
ZEPHYR_WS ?= $(HOME)/zephyrproject
ZEPHYR_SDK ?= $(HOME)/zephyr-sdk-1.0.1
WEST ?= $(HOME)/zephyr-venv/bin/west
fw-test: $(BUILD)/implant.bin
	@mkdir -p $(OUT)
	gcc -std=c11 -O1 -g -Wall -Wextra -Werror -fsanitize=address,undefined -Ifw/core -o $(OUT)/fw_test \
	  fw/tests/test_main.c fw/core/ice40_cfg.c fw/core/relay.c fw/core/status.c
	$(OUT)/fw_test $(BUILD)/implant.bin
	$(PY) -c "import sys,subprocess; sys.path.insert(0,'host'); from ble_link import decode_status; \
	  h=subprocess.check_output(['$(OUT)/fw_test','--status-sample']).decode().strip(); d=decode_status(bytes.fromhex(h)); \
	  ok=d['battery_mv']==3871 and d['uplink_bytes']==123456789 and d['flags']==['charging','fpga-ok','always-on']; \
	  print('RESULT:', 'PASS - host status decoder matches the firmware' if ok else 'FAIL', d); sys.exit(not ok)"

fw: $(BUILD)/implant.bin
	PATH=$(dir $(WEST)):$$PATH ZEPHYR_BASE=$(ZEPHYR_WS)/zephyr ZEPHYR_SDK_INSTALL_DIR=$(ZEPHYR_SDK) \
	  ZEPHYR_TOOLCHAIN_VARIANT=zephyr $(WEST) build -p auto -b nrf52dk/nrf52832 -d $(OUT)/fw fw/app \
	  -- -DBITSTREAM=$(CURDIR)/$(BUILD)/implant.bin
	@echo "firmware: $(OUT)/fw/zephyr/zephyr.hex"

# Python environment for the BLE host tools (bleak), on top of the system packages
venv: .venv/bin/activate
.venv/bin/activate:
	python3 -m venv --system-site-packages .venv
	.venv/bin/pip install -q bleak

# implant PCB: schematic + board from hardware/implant/design.py, then ERC and DRC
pcb:
	cd hardware/implant && $(PY) gen_sch.py && ./route_check.sh
	kicad-cli sch erc -o $(OUT)/erc.rpt hardware/implant/fpgaxon_implant.kicad_sch
	kicad-cli sch export pdf -o hardware/implant/fpgaxon_implant_schematic.pdf hardware/implant/fpgaxon_implant.kicad_sch
	kicad-cli pcb drc --schematic-parity -o $(OUT)/drc.rpt hardware/implant/fpgaxon_implant.kicad_pcb

# electrode impedance sweep through the full chip's pins with an RHD model on SPI
zcheck:
	$(call vbuild,tb_zcheck,tb/tb_zcheck.sv $(TOP_RTL))
	$(PY) host/zcheck.py --write-hex $(OUT)/zcheck_downlink.hex
	$(OUT)/obj_tb_zcheck/tb_zcheck +in=$(OUT)/zcheck_downlink.hex +out=$(OUT)/zcheck_out.hex +log=$(OUT)/zcheck_log.txt
	$(PY) host/zcheck.py --check $(OUT)/zcheck_out.hex --log $(OUT)/zcheck_log.txt

# 32-channel board top through its pins (uses the 4 x 8 data from check32)
top32: check32
	$(VERILATOR) --binary -j 0 $(VFLAGS) --top-module tb_top -GN_CH=32 -Mdir $(OUT)/obj_tb_top32 -o tb_top32 tb/tb_top.sv $(TOP_RTL)
	$(PY) host/hil.py --n-ch 32 --samples $(OUT)/ch32/samples.hex --frames 6000 --write-hex $(OUT)/ch32/downlink.hex
	$(OUT)/obj_tb_top32/tb_top32 +in=$(OUT)/ch32/downlink.hex +out=$(OUT)/ch32/top_out.hex
	$(PY) host/hil.py --n-ch 32 --samples $(OUT)/ch32/samples.hex --frames 6000 --check $(OUT)/ch32/top_out.hex

host: check
	$(PY) host/receiver.py --hex $(OUT)/rtl_out.hex --decoder $(OUT)/decoder.npz
	$(PY) host/receiver.py --hex $(OUT)/rtl_out.hex --corrupt 2e-3

test: check sort spi uart cmd host top zcheck fw-test formal

synth: $(BUILD)/fpgaxon.bin
$(BUILD)/fpgaxon.json: $(TOP_RTL)
	@mkdir -p $(BUILD)
	yosys -q -l $(BUILD)/yosys.log -p "read_verilog -sv $(TOP_RTL); synth_ice40 -dsp -top fpgaxon_top -json $@"
	@grep -A30 "Printing statistics" $(BUILD)/yosys.log | grep -E "SB_|cells" || true
$(BUILD)/fpgaxon.asc: $(BUILD)/fpgaxon.json syn/icebreaker.pcf
	nextpnr-ice40 --up5k --package sg48 --freq 12 --json $< --pcf syn/icebreaker.pcf \
	  --asc $@ --log $(BUILD)/nextpnr.log -q
	@grep -E "Max frequency|ICESTORM_LC|ICESTORM_RAM|ICESTORM_DSP" $(BUILD)/nextpnr.log | tail -6
$(BUILD)/fpgaxon.bin: $(BUILD)/fpgaxon.asc
	icepack $< $@

# 32-channel board build (RHD2132, 24 MHz from the PLL)
synth32:
	@mkdir -p $(BUILD)
	yosys -q -l $(BUILD)/yosys32.log -p "read_verilog -sv $(TOP_RTL); chparam -set N_CH 32 fpgaxon_top; synth_ice40 -dsp -top fpgaxon_top -json $(BUILD)/fpgaxon32.json"
	nextpnr-ice40 --up5k --package sg48 --freq 24 --json $(BUILD)/fpgaxon32.json --pcf syn/icebreaker.pcf \
	  --asc $(BUILD)/fpgaxon32.asc --log $(BUILD)/nextpnr32.log -q
	@grep -E "Max frequency|ICESTORM_LC|ICESTORM_RAM|ICESTORM_PLL" $(BUILD)/nextpnr32.log | tail -5
	icepack $(BUILD)/fpgaxon32.asc $(BUILD)/fpgaxon32.bin

# the routed implant board as a 3D model for the Blender scene
pcb3d: $(OUT)/pcb3d/implant.glb
$(OUT)/pcb3d/implant.glb: hardware/implant/fpgaxon_implant.kicad_pcb hardware/implant/export_3d.py
	$(PY) hardware/implant/export_3d.py $@

blender: $(OUT)/samples.hex $(OUT)/pcb3d/implant.glb
	$(BLENDER) -b --factory-startup -P blender/build_scene.py -- --data $(OUT)/blender_data.json --out $(OUT) $(ARGS)

# array close-up animation (1 s simulated at 10x slow motion) -> docs/images/array_anim.gif
anim: $(OUT)/samples.hex $(OUT)/pcb3d/implant.glb
	rm -rf $(OUT)/renders/array_anim
	$(BLENDER) -b --factory-startup -P blender/build_scene.py -- --data $(OUT)/blender_data.json --out $(OUT) \
	  --no-stills --render-anim --anim-res 640x360 --anim-samples 8 --anim-frames 120,359 --anim-step 2
	$(PY) -c "import glob; from PIL import Image; f=[Image.open(p).convert('RGB').resize((480,270), Image.LANCZOS).quantize(64, dither=Image.Dither.NONE) for p in sorted(glob.glob('$(OUT)/renders/array_anim/*.png'))[::2]]; f[0].save('docs/images/array_anim.gif', save_all=True, append_images=f[1:], duration=160, loop=0, optimize=True)"

clean:
	rm -rf $(OUT) $(BUILD) formal/cobs_prove formal/cobs_cover formal/fifo_prove formal/cmd_prove formal/cmd_cover
