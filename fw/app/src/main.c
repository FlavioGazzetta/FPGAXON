/* FPGAXON implant firmware (nRF52832).
 *
 * At boot the nRF52 loads the iCE40 with the bitstream linked into this image,
 * then advertises over BLE. While a paired host is connected (or always, if the
 * host asked for it) the 12 MHz oscillator runs, the recording core is out of
 * reset and its packet stream is relayed to the host; otherwise the core is held
 * in reset with its clock stopped. Recording stops below 3.40 V and resumes above
 * 3.55 V. Status (battery, charger, counters) goes to the host once a second. */
#include <zephyr/kernel.h>
#include <zephyr/logging/log.h>

#include "ble.h"
#include "board.h"
#include "ice40_cfg.h"
#include "relay.h"
#include "status.h"

LOG_MODULE_REGISTER(main, LOG_LEVEL_INF);

static struct relay uplink;
static volatile int always_on, reconfigure, status_now;

static void on_ctrl(struct ctrl c)
{
	switch (c.cmd) {
	case CTRL_RECONFIGURE:
		reconfigure = 1;
		break;
	case CTRL_ALWAYS_ON:
		always_on = c.arg;
		break;
	case CTRL_STATUS:
		status_now = 1;
		break;
	default:
		break;
	}
}

int main(void)
{
	relay_init(&uplink);
	if (board_init(&uplink)) {
		LOG_ERR("board init failed");
		return 0;
	}
	int cfg = board_configure_fpga();
	if (ble_init(&uplink, on_ctrl)) {
		LOG_ERR("bluetooth init failed");
		return 0;
	}

	int mv = board_battery_mv();
	struct policy_out pol = {0};
	int64_t next_batt = 0, next_stat = 0;
	for (;;) {
		int64_t now = k_uptime_get();
		if (reconfigure) {
			reconfigure = 0;
			cfg = board_configure_fpga();
			pol.record = 0;
		}
		if (now >= next_batt) {
			int v = board_battery_mv();
			mv = v > 0 ? v : mv;
			next_batt = now + 10000;
		}
		struct policy_in in = {ble_connected(), always_on, (uint16_t)(mv > 0 ? mv : 0), pol.low_batt};
		struct policy_out want = policy(in);
		want.record &= cfg == ICE40_OK;
		if (want.record != pol.record) {
			board_record(want.record);
		}
		pol = want;

		ble_pump();

		if (now >= next_stat || status_now) {
			struct status s = {
				.flags = (board_charging() ? ST_CHARGING : 0) | (cfg == ICE40_OK ? ST_FPGA_OK : 0) |
					 (pol.record ? ST_RECORDING : 0) | (pol.low_batt ? ST_LOW_BATT : 0) |
					 (always_on ? ST_ALWAYS_ON : 0),
				.batt_mv = (uint16_t)(mv > 0 ? mv : 0),
				.up_bytes = uplink.bytes_in,
				.dropped = uplink.bytes_dropped,
				.frames_dropped = uplink.frames_dropped,
				.cfg_result = (int8_t)cfg,
			};
			uint8_t b[STATUS_LEN];
			status_encode(&s, b);
			ble_status(b);
			status_now = 0;
			next_stat = now + 1000;
		}
		board_watchdog_feed();
		k_msleep(pol.record ? 2 : 50);
	}
	return 0;
}
