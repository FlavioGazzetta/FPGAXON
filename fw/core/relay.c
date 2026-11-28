#include "relay.h"

#include <string.h>

#define MASK (RELAY_SIZE - 1)

void relay_init(struct relay *r)
{
	memset(r, 0, sizeof(*r));
}

size_t relay_used(const struct relay *r)
{
	return (r->head - r->tail) & 0xFFFFFFFFu;
}

static size_t space(const struct relay *r)
{
	return RELAY_SIZE - relay_used(r);
}

static void push(struct relay *r, uint8_t b)
{
	r->buf[r->head & MASK] = b;
	r->head = r->head + 1;
}

void relay_put(struct relay *r, const uint8_t *data, size_t len)
{
	for (size_t i = 0; i < len; i++) {
		uint8_t b = data[i];
		r->bytes_in++;
		if (r->dropping) {
			r->bytes_dropped++;
			if (b == 0) {
				r->dropping = 0;
				r->need_delim = 1;
			}
			continue;
		}
		if (r->need_delim) {
			/* close the cut frame before anything else is queued */
			if (space(r) < 2) {
				r->bytes_dropped++;
				r->dropping = (b != 0);
				r->frames_dropped += (b != 0);
				continue;
			}
			push(r, 0);
			r->need_delim = 0;
		}
		if (space(r) < 2) { /* keep one byte free for the closing 00 */
			r->bytes_dropped++;
			r->frames_dropped++;
			if (b != 0) {
				r->dropping = 1;
			} else {
				r->need_delim = 1;
			}
			continue;
		}
		push(r, b);
	}
}

size_t relay_peek(const struct relay *r, uint8_t *out, size_t max)
{
	size_t n = relay_used(r);
	if (n > max) {
		n = max;
	}
	uint32_t t = r->tail;
	for (size_t i = 0; i < n; i++) {
		out[i] = r->buf[(t + i) & MASK];
	}
	return n;
}

void relay_consume(struct relay *r, size_t n)
{
	size_t used = relay_used(r);
	r->tail = r->tail + (uint32_t)(n < used ? n : used);
}
