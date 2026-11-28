#include "status.h"

uint16_t battery_mv(int16_t code)
{
	if (code < 0) {
		code = 0;
	}
	/* V = code / 4096 * 3.6 V * 2 */
	return (uint16_t)(((uint32_t)code * 7200u + 2048u) / 4096u);
}

struct policy_out policy(struct policy_in in)
{
	struct policy_out o;
	o.low_batt = in.low_batt ? (in.batt_mv < BATT_RESUME_MV) : (in.batt_mv < BATT_STOP_MV);
	o.record = !o.low_batt && (in.connected || in.always_on);
	return o;
}

static void put16(uint8_t *p, uint32_t v)
{
	p[0] = (uint8_t)v;
	p[1] = (uint8_t)(v >> 8);
}

static void put32(uint8_t *p, uint32_t v)
{
	put16(p, v);
	put16(p + 2, v >> 16);
}

void status_encode(const struct status *s, uint8_t out[STATUS_LEN])
{
	out[0] = 1;
	out[1] = s->flags;
	put16(out + 2, s->batt_mv);
	put32(out + 4, s->up_bytes);
	put32(out + 8, s->dropped);
	put16(out + 12, s->frames_dropped > 0xFFFF ? 0xFFFF : s->frames_dropped);
	out[14] = (uint8_t)s->cfg_result;
	out[15] = 0;
}

struct ctrl ctrl_parse(const uint8_t *d, size_t len)
{
	struct ctrl c = {CTRL_BAD, 0};
	if (len == 1 && d[0] == CTRL_RECONFIGURE) {
		c.cmd = CTRL_RECONFIGURE;
	} else if (len == 2 && d[0] == CTRL_ALWAYS_ON && d[1] <= 1) {
		c.cmd = CTRL_ALWAYS_ON;
		c.arg = d[1];
	} else if (len == 1 && d[0] == CTRL_STATUS) {
		c.cmd = CTRL_STATUS;
	}
	return c;
}
