/* Uplink relay: bytes from the FPGA's UART (COBS frames, each ending in 00) are
 * queued here and sent over BLE in notification-sized chunks. The host parser
 * (host/receiver.py StreamParser) accepts any chunking.
 *
 * On overflow the relay drops whole frames: it discards bytes up to and including
 * the next 00, then writes one 00 so the partial frame already queued is closed off
 * on its own (the host rejects it by CRC) and the next frame arrives intact.
 * Single producer (UART interrupt), single consumer (BLE thread), lock-free. */
#ifndef RELAY_H
#define RELAY_H

#include <stddef.h>
#include <stdint.h>

#define RELAY_SIZE 8192 /* power of two; ~300 ms of the 26 kB/s uplink */

struct relay {
	uint8_t buf[RELAY_SIZE];
	volatile uint32_t head; /* written by the producer */
	volatile uint32_t tail; /* written by the consumer */
	uint8_t dropping;       /* discarding the rest of a frame after an overflow */
	uint8_t need_delim;     /* a 00 has to be queued before the next frame */
	uint32_t bytes_in;
	uint32_t bytes_dropped;
	uint32_t frames_dropped;
};

void relay_init(struct relay *r);
/* Producer: queue received bytes. */
void relay_put(struct relay *r, const uint8_t *data, size_t len);
/* Consumer: copy up to max bytes into out, without removing them. Returns the count. */
size_t relay_peek(const struct relay *r, uint8_t *out, size_t max);
/* Consumer: remove n bytes after they were sent. */
void relay_consume(struct relay *r, size_t n);
size_t relay_used(const struct relay *r);

#endif
