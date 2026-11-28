# FPGAXON implant firmware for the nRF52832 (Zephyr).
#   west build -b nrf52dk/nrf52832 fw/app -- -DBITSTREAM=$PWD/syn/build/implant.bin
cmake_minimum_required(VERSION 3.20.0)
find_package(Zephyr REQUIRED HINTS $ENV{ZEPHYR_BASE})
project(fpgaxon_fw)

target_sources(app PRIVATE
  src/main.c
  src/board.c
  src/ble.c
  ../core/ice40_cfg.c
  ../core/relay.c
  ../core/status.c
)
target_include_directories(app PRIVATE ../core src)

# the iCE40 bitstream (make synth_implant) is linked into the firmware image
set(BITSTREAM ${CMAKE_CURRENT_SOURCE_DIR}/../../syn/build/implant.bin CACHE FILEPATH "iCE40 bitstream")
if(NOT EXISTS ${BITSTREAM})
  message(FATAL_ERROR "no bitstream at ${BITSTREAM}: run 'make synth_implant' first")
endif()
generate_inc_file_for_target(app ${BITSTREAM} ${ZEPHYR_BINARY_DIR}/include/generated/bitstream.inc)
