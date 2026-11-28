/* Host tests of the firmware core (make fw-test).
 *   - ice40_configure against a model of the iCE40 that checks every timing rule
 *     of Lattice FPGA-TN-02001 section 13.2, with the real implant bitstream
 *   - the relay under random overflow: the stream the host receives must never
 *     contain two frames spliced together
 *   - battery conversion, power policy, status and control encodings */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "ice40_cfg.h"
#include "relay.h"
#include "status.h"

static int fails, checks;
#define CHECK(c, ...)                                   \
	do {                                                \
		checks++;                                       \
		if (!(c)) {                                     \
			fails++;                                    \
			printf("FAIL %s:%d: ", __FILE__, __LINE__); \
			printf(__VA_ARGS__);                        \
			printf("\n");                               \
		}                                               \
	} while (0)

/* ------------------------------------------------------------- iCE40 model */
struct fpga {
	double t_us;          /* virtual time */
	double sck_mhz;
	int creset, ss, spi_mode;
	double t_low, t_release;
	int errors;
	unsigned dummy_before; /* clocks with SS high before the image */
	uint8_t *rx;
	size_t n_rx, cap;
	const uint8_t *expect;
	size_t n_expect;
	int image_done, cdone;
	unsigned clocks_after_image, clocks_after_cdone, cdone_after; /* CDONE rises after this many clocks */
};

static void m_creset(void *c, int lv)
{
	struct fpga *f = c;
	if (f->creset && !lv) {
		f->t_low = f->t_us;
		f->spi_mode = 0;
		f->cdone = 0;
		f->image_done = 0;
		f->n_rx = 0;
		f->dummy_before = 0;
	}
	if (!f->creset && lv) {
		if (f->t_us - f->t_low < 0.2) {
			printf("  model: CRESET_B low for only %.3f us\n", f->t_us - f->t_low);
			f->errors++;
		}
		if (f->ss != 0) {
			printf("  model: CRESET_B released with SPI_SS high (would boot from flash)\n");
			f->errors++;
		}
		f->spi_mode = 1;
		f->t_release = f->t_us;
	}
	f->creset = lv;
}

static void m_ss(void *c, int lv)
{
	struct fpga *f = c;
	if (f->ss == 0 && lv == 1 && f->n_rx > 0 && !f->image_done) {
		f->image_done = 1;
	}
	f->ss = lv;
}

static int m_spi(void *c, const uint8_t *buf, size_t len)
{
	struct fpga *f = c;
	if (f->creset && f->spi_mode && f->t_us - f->t_release < 1200.0) {
		printf("  model: clocks %.0f us after CRESET_B release (needs 1200)\n", f->t_us - f->t_release);
		f->errors++;
	}
	unsigned clk = (unsigned)len * 8;
	f->t_us += clk / f->sck_mhz;
	if (!f->spi_mode) {
		return 0;
	}
	if (f->ss == 1 && f->n_rx == 0) {
		f->dummy_before += clk;
	} else if (f->ss == 0 && !f->image_done) {
		if (f->dummy_before < 8) {
			printf("  model: image started after only %u dummy clocks\n", f->dummy_before);
			f->errors++;
		}
		if (f->n_rx + len > f->cap) {
			f->cap = (f->n_rx + len) * 2;
			f->rx = realloc(f->rx, f->cap);
		}
		memcpy(f->rx + f->n_rx, buf, len);
		f->n_rx += len;
	} else if (f->image_done) {
		if (!f->cdone) {
			f->clocks_after_image += clk;
			int good = f->n_rx == f->n_expect && !memcmp(f->rx, f->expect, f->n_expect);
			if (good && f->clocks_after_image >= f->cdone_after) {
				f->cdone = 1;
			}
		} else {
			f->clocks_after_cdone += clk;
		}
	}
	return 0;
}

static int m_cdone(void *c)
{
	return ((struct fpga *)c)->cdone;
}

static void m_delay(void *c, uint32_t us)
{
	((struct fpga *)c)->t_us += us;
}

static void test_ice40(const uint8_t *img, size_t len, const char *what)
{
	struct fpga f = {0};
	f.creset = 1;
	f.ss = 1;
	f.sck_mhz = 8.0;
	f.expect = img;
	f.n_expect = len;
	f.cdone_after = 40;
	struct ice40_hal hal = {&f, m_creset, m_ss, m_spi, m_cdone, m_delay};

	int r = ice40_configure(&hal, img, len);
	CHECK(r == ICE40_OK, "%s: configure returned %d", what, r);
	CHECK(f.errors == 0, "%s: %d timing violations", what, f.errors);
	CHECK(f.n_rx == len && !memcmp(f.rx, img, len), "%s: image received %zu of %zu bytes", what, f.n_rx, len);
	CHECK(f.clocks_after_cdone >= ICE40_USER_CLOCKS, "%s: %u clocks after CDONE", what, f.clocks_after_cdone);
	printf("  %s: %zu bytes in %.1f ms at %.0f MHz, CDONE after %u clocks, %u clocks after it\n", what, len,
	       f.t_us / 1000, f.sck_mhz, f.clocks_after_image, f.clocks_after_cdone);

	/* a corrupted image: CDONE never rises and the error is reported */
	uint8_t *bad = malloc(len);
	memcpy(bad, img, len);
	bad[len / 2] ^= 0x5A;
	struct fpga g = {0};
	g.creset = 1;
	g.ss = 1;
	g.sck_mhz = 8.0;
	g.expect = img;
	g.n_expect = len;
	g.cdone_after = 40;
	struct ice40_hal hal2 = {&g, m_creset, m_ss, m_spi, m_cdone, m_delay};
	CHECK(ice40_configure(&hal2, bad, len) == ICE40_ERR_NO_CDONE, "%s: corrupt image not reported", what);
	CHECK(g.clocks_after_image <= ICE40_CDONE_CLOCKS + 8, "%s: %u clocks waiting for CDONE", what, g.clocks_after_image);

	/* not a bitstream at all */
	uint8_t junk[64] = {0};
	CHECK(ice40_configure(&hal2, junk, sizeof(junk)) == ICE40_ERR_IMAGE, "%s: junk image accepted", what);
	free(bad);
	free(f.rx);
	free(g.rx);
}

/* ------------------------------------------------------------- relay */
static uint32_t rng = 12345;
static uint32_t rnd(void)
{
	rng ^= rng << 13;
	rng ^= rng >> 17;
	rng ^= rng << 5;
	return rng;
}

static void test_relay(void)
{
	static struct relay r;
	relay_init(&r);

	/* frames: random non-zero bytes, each a different length, then 00 */
	enum { NF = 6000 };
	static uint8_t frame[NF][48];
	static int flen[NF];
	for (int i = 0; i < NF; i++) {
		flen[i] = 5 + (int)(rnd() % 40);
		for (int k = 0; k < flen[i]; k++) {
			frame[i][k] = (uint8_t)(1 + rnd() % 255);
		}
		frame[i][0] = (uint8_t)(i & 0x7F) + 1;           /* tag */
		frame[i][1] = (uint8_t)((i >> 7) & 0x7F) + 1;
	}
	static uint8_t out[400000];
	size_t n_out = 0;
	size_t sent = 0;
	int stall = 0;
	for (int i = 0; i < NF; i++) {
		relay_put(&r, frame[i], (size_t)flen[i]);
		uint8_t z = 0;
		relay_put(&r, &z, 1);
		/* consumer: sometimes stalls for a while (radio busy), then drains in chunks */
		if (stall > 0) {
			stall--;
			continue;
		}
		if (rnd() % 400 == 0) {
			stall = 150 + (int)(rnd() % 300);
		}
		uint8_t chunk[244];
		size_t k = relay_peek(&r, chunk, 1 + rnd() % 244);
		memcpy(out + n_out, chunk, k);
		n_out += k;
		relay_consume(&r, k);
		sent += k;
	}
	for (;;) {
		uint8_t chunk[244];
		size_t k = relay_peek(&r, chunk, sizeof(chunk));
		if (!k) {
			break;
		}
		memcpy(out + n_out, chunk, k);
		n_out += k;
		relay_consume(&r, k);
	}

	/* split the received stream at 00: every piece must be a whole frame or a
	 * prefix of one (cut by an overflow), never two frames run together */
	int whole = 0, cut = 0, bad = 0, last = -1, order_ok = 1;
	size_t s0 = 0;
	for (size_t i = 0; i <= n_out; i++) {
		if (i < n_out && out[i] != 0) {
			continue;
		}
		size_t len = i - s0;
		if (len >= 2) {
			int id = (out[s0] - 1) | ((out[s0 + 1] - 1) << 7);
			if (id < NF && len <= (size_t)flen[id] && !memcmp(out + s0, frame[id], len)) {
				if (len == (size_t)flen[id]) {
					whole++;
				} else {
					cut++;
				}
				order_ok &= id > last;
				last = id;
			} else {
				bad++;
			}
		} else if (len == 1) {
			cut++;
		}
		s0 = i + 1;
	}
	CHECK(bad == 0, "relay: %d spliced or corrupted frames", bad);
	CHECK(order_ok, "relay: frames out of order");
	CHECK(r.frames_dropped > 0, "relay: the test never overflowed the buffer");
	CHECK(whole + (int)r.frames_dropped >= NF - cut, "relay: frames unaccounted for");
	printf("  relay: %d frames, %d delivered whole, %d cut by overflow, %u dropped, %u bytes dropped\n", NF, whole,
	       cut, r.frames_dropped, r.bytes_dropped);
}

/* ------------------------------------------------------------- status */
static void test_status(void)
{
	CHECK(battery_mv(0) == 0, "battery 0");
	CHECK(battery_mv(-5) == 0, "battery negative");
	CHECK(battery_mv(2048) == 3600, "battery mid %u", battery_mv(2048));
	unsigned v = battery_mv(2105);
	CHECK(v >= 3698 && v <= 3702, "battery 3.7 V -> %u", v);

	struct policy_in in = {1, 0, 3700, 0};
	CHECK(policy(in).record == 1, "record while connected");
	in.connected = 0;
	CHECK(policy(in).record == 0, "idle when nobody is connected");
	in.always_on = 1;
	CHECK(policy(in).record == 1, "always-on records unconnected");
	in.batt_mv = 3390;
	struct policy_out o = policy(in);
	CHECK(o.record == 0 && o.low_batt == 1, "low battery stops recording");
	in.low_batt = 1;
	in.batt_mv = 3500;
	CHECK(policy(in).low_batt == 1, "hysteresis holds below resume level");
	in.batt_mv = 3560;
	CHECK(policy(in).low_batt == 0 && policy(in).record == 1, "resumes above resume level");

	struct status s = {ST_FPGA_OK | ST_RECORDING, 3712, 0x01020304, 7, 70000, ICE40_ERR_NO_CDONE};
	uint8_t b[STATUS_LEN];
	status_encode(&s, b);
	CHECK(b[0] == 1 && b[1] == 0x06 && b[2] == (3712 & 0xFF) && b[3] == (3712 >> 8), "status header");
	CHECK(b[4] == 4 && b[7] == 1 && b[8] == 7 && b[12] == 0xFF && b[13] == 0xFF, "status counters");
	CHECK((int8_t)b[14] == ICE40_ERR_NO_CDONE, "status result");

	uint8_t c1[] = {1}, c2[] = {2, 1}, c3[] = {3}, c4[] = {2, 7}, c5[] = {9};
	CHECK(ctrl_parse(c1, 1).cmd == CTRL_RECONFIGURE, "ctrl reconfigure");
	CHECK(ctrl_parse(c2, 2).cmd == CTRL_ALWAYS_ON && ctrl_parse(c2, 2).arg == 1, "ctrl always on");
	CHECK(ctrl_parse(c3, 1).cmd == CTRL_STATUS, "ctrl status");
	CHECK(ctrl_parse(c4, 2).cmd == CTRL_BAD && ctrl_parse(c5, 1).cmd == CTRL_BAD && ctrl_parse(c1, 0).cmd == CTRL_BAD,
	      "ctrl rejects bad commands");
}

static uint8_t *load(const char *path, size_t *len)
{
	FILE *fp = fopen(path, "rb");
	if (!fp) {
		return NULL;
	}
	fseek(fp, 0, SEEK_END);
	*len = (size_t)ftell(fp);
	fseek(fp, 0, SEEK_SET);
	uint8_t *b = malloc(*len);
	if (fread(b, 1, *len, fp) != *len) {
		free(b);
		b = NULL;
	}
	fclose(fp);
	return b;
}

int main(int argc, char **argv)
{
	if (argc > 1 && !strcmp(argv[1], "--status-sample")) { /* for the host decoder test */
		struct status s = {ST_CHARGING | ST_FPGA_OK | ST_ALWAYS_ON, 3871, 123456789, 4242, 17, ICE40_ERR_NO_CDONE};
		uint8_t b[STATUS_LEN];
		status_encode(&s, b);
		for (int i = 0; i < STATUS_LEN; i++) {
			printf("%02x", b[i]);
		}
		printf("\n");
		return 0;
	}
	size_t len;
	uint8_t *img = argc > 1 ? load(argv[1], &len) : NULL;
	if (img) {
		test_ice40(img, len, argv[1]);
		free(img);
	} else {
		static uint8_t synth[4096];
		for (size_t i = 0; i < sizeof(synth); i++) {
			synth[i] = (uint8_t)(rnd());
		}
		memcpy(synth + 4, "\x7E\xAA\x99\x7E", 4);
		test_ice40(synth, sizeof(synth), "synthetic image");
	}
	test_relay();
	test_status();
	printf("%d checks, %d failures\n", checks, fails);
	printf("RESULT: %s\n", fails ? "FAIL" : "PASS - firmware core");
	return fails != 0;
}
