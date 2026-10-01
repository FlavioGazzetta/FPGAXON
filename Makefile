# FPGAXON - brain-chip interface prototype
#
#   make sim       software brain model + bit-exact chip model (writes out/)
#   make rtl       run the RTL testbench on out/samples.hex
#   make check     compare RTL output with the Python chip model
#   make test      sim + rtl + check + SPI AFE testbench
#   make synth     synthesize, place & route for iCE40 UP5K (iCEBreaker)
#   make blender   build the 3D implant scene and render stills
#   make all       everything

PY      ?= python3
BLENDER ?= blender
OUT     := out
RTL     := rtl/spike_dsp.v rtl/sync_fifo.v rtl/packetizer.v rtl/fpgaxon_core.v
TOP_RTL := $(RTL) rtl/afe_spi_master.v rtl/uart_tx.v rtl/fpgaxon_top.v
BUILD   := syn/build

.PHONY: all sim rtl check test spi synth blender clean

all: test synth blender

sim: $(OUT)/samples.hex
$(OUT)/samples.hex: $(wildcard sim/*.py sim/fpgaxon_sim/*.py)
	$(PY) sim/run_sim.py --out $(OUT)

$(OUT)/tb_core.vvp: $(RTL) tb/tb_core.v
	@mkdir -p $(OUT)
	iverilog -g2005 -Wall -Wno-timescale -o $@ tb/tb_core.v $(RTL)

rtl: $(OUT)/tb_core.vvp $(OUT)/samples.hex
	vvp -n $(OUT)/tb_core.vvp +samples=$(OUT)/samples.hex +out=$(OUT)/rtl_out.hex $(VVPFLAGS)

check: rtl
	$(PY) sim/check_rtl.py --samples $(OUT)/samples.hex --rtl $(OUT)/rtl_out.hex

spi:
	@mkdir -p $(OUT)
	iverilog -g2005 -Wall -Wno-timescale -o $(OUT)/tb_afe_spi.vvp tb/tb_afe_spi.v rtl/afe_spi_master.v
	vvp -n $(OUT)/tb_afe_spi.vvp

test: check spi

synth: $(BUILD)/fpgaxon.bin
$(BUILD)/fpgaxon.json: $(TOP_RTL)
	@mkdir -p $(BUILD)
	yosys -q -l $(BUILD)/yosys.log -p "synth_ice40 -top fpgaxon_top -json $@" $(TOP_RTL)
	@grep -A30 "Printing statistics" $(BUILD)/yosys.log | grep -E "SB_|cells" || true
$(BUILD)/fpgaxon.asc: $(BUILD)/fpgaxon.json syn/icebreaker.pcf
	nextpnr-ice40 --up5k --package sg48 --freq 12 --json $< --pcf syn/icebreaker.pcf \
	  --asc $@ --log $(BUILD)/nextpnr.log -q
	@grep -E "Max frequency|ICESTORM_LC|ICESTORM_RAM|ICESTORM_DSP" $(BUILD)/nextpnr.log | tail -6
$(BUILD)/fpgaxon.bin: $(BUILD)/fpgaxon.asc
	icepack $< $@

blender: $(OUT)/samples.hex
	$(BLENDER) -b --factory-startup -P blender/build_scene.py -- --data $(OUT)/blender_data.json --out $(OUT)

clean:
	rm -rf $(OUT) $(BUILD)
