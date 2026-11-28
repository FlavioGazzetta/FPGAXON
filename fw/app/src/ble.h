/* BLE link to the host (host/ble_link.py). One service, four characteristics:
 *   uplink   notify  the FPGA's packet stream (COBS frames), in MTU-sized chunks
 *   downlink write   command frames for the FPGA (cmd_dec.sv), passed to its UART
 *   control  write   firmware commands (status.h ctrl_parse)
 *   status   read, notify  status.h status_encode, once a second while connected
 * All four need an authenticated, encrypted link (LE Secure Connections). */
#ifndef BLE_H
#define BLE_H

#include <stddef.h>
#include <stdint.h>

#include "relay.h"
#include "status.h"

typedef void (*ctrl_handler_t)(struct ctrl c);

int ble_init(struct relay *uplink, ctrl_handler_t on_ctrl);
int ble_connected(void);
/* Send what the relay holds; call often. Returns bytes sent. */
size_t ble_pump(void);
void ble_status(const uint8_t s[STATUS_LEN]);

#endif
