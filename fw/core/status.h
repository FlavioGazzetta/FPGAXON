/* Battery, charger and power policy, and the BLE status / control encoding. */
#ifndef STATUS_H
#define STATUS_H

#include <stddef.h>
#include <stdint.h>

/* Battery voltage from the nRF52 SAADC: 12-bit, gain 1/6, internal 0.6 V reference
 * (3.6 V full scale), behind the 4.7 M / 4.7 M divider on VSENSE (x2). */
uint16_t battery_mv(int16_t saadc_code);

#define BATT_STOP_MV 3400  /* below this the 3.3 V rail droops: stop recording */
#define BATT_RESUME_MV 3550 /* hysteresis */

struct policy_in {
	uint8_t connected;   /* a BLE central is connected */
	uint8_t always_on;   /* record even with nobody connected (set by the host) */
	uint16_t batt_mv;
	uint8_t low_batt;    /* previous state, for hysteresis */
};

struct policy_out {
	uint8_t record;      /* oscillator on, FPGA configured and out of reset */
	uint8_t low_batt;
};

struct policy_out policy(struct policy_in in);

/* Status characteristic, 16 bytes little endian:
 *   0 version (1)  1 flags  2-3 battery mV  4-7 uplink bytes  8-11 bytes dropped
 *   12-13 frames dropped (saturating)  14 FPGA configuration result  15 reserved
 * flags: bit0 charging, bit1 FPGA configured, bit2 recording, bit3 low battery,
 *        bit4 always on */
#define STATUS_LEN 16
#define ST_CHARGING 0x01
#define ST_FPGA_OK 0x02
#define ST_RECORDING 0x04
#define ST_LOW_BATT 0x08
#define ST_ALWAYS_ON 0x10

struct status {
	uint8_t flags;
	uint16_t batt_mv;
	uint32_t up_bytes;
	uint32_t dropped;
	uint32_t frames_dropped;
	int8_t cfg_result;
};

void status_encode(const struct status *s, uint8_t out[STATUS_LEN]);

/* Control characteristic: one command per write.
 *   01           reconfigure the FPGA
 *   02 00|01     always-on recording off / on
 *   03           send a status notification now */
enum ctrl_cmd { CTRL_NONE = 0, CTRL_RECONFIGURE = 1, CTRL_ALWAYS_ON = 2, CTRL_STATUS = 3, CTRL_BAD = -1 };

struct ctrl {
	enum ctrl_cmd cmd;
	uint8_t arg;
};

struct ctrl ctrl_parse(const uint8_t *data, size_t len);

#endif
