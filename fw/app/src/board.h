/* Board layer: the implant's pins and peripherals behind small functions. */
#ifndef BOARD_H
#define BOARD_H

#include <stddef.h>
#include <stdint.h>

#include "relay.h"

int board_init(struct relay *uplink);
/* Load the bitstream linked into the firmware. Returns enum ice40_result. */
int board_configure_fpga(void);
/* Recording on: oscillator on, core out of reset, UART receiving. Off: the reverse. */
void board_record(int on);
/* Downlink: send bytes to the FPGA's UART (COBS command frames from the host). */
int board_downlink(const uint8_t *data, size_t len);
int board_battery_mv(void);   /* negative on error */
int board_charging(void);
void board_watchdog_feed(void);

#endif
