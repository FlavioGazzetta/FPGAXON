/* iCE40 configuration as SPI peripheral, by the nRF52 (Lattice FPGA-TN-02001 v3.4,
 * section 13.2 and figure 13.3). Portable: the board supplies the pin and SPI
 * functions, so the sequence is tested on the host (fw/tests/test_ice40.c). */
#ifndef ICE40_CFG_H
#define ICE40_CFG_H

#include <stddef.h>
#include <stdint.h>

struct ice40_hal {
	void *ctx;
	void (*creset)(void *ctx, int level);   /* CRESET_B */
	void (*ss)(void *ctx, int level);       /* SPI_SS, a GPIO: it has to be high during dummy clocks */
	int (*spi_write)(void *ctx, const uint8_t *buf, size_t len); /* mode 3, MSB first, 1..25 MHz */
	int (*cdone)(void *ctx);                /* CDONE level */
	void (*delay_us)(void *ctx, uint32_t us);
};

enum ice40_result {
	ICE40_OK = 0,
	ICE40_ERR_SPI = -1,      /* the SPI transfer failed */
	ICE40_ERR_NO_CDONE = -2, /* image sent, CDONE stayed low */
	ICE40_ERR_IMAGE = -3,    /* not an iCE40 bitstream (no 0x7EAA997E sync word) */
};

#define ICE40_RESET_US 1     /* CRESET_B low: at least 200 ns */
#define ICE40_CLEAR_US 1200  /* after CRESET_B high, before any clock: memory clear */
#define ICE40_CDONE_CLOCKS 100 /* clocks allowed for CDONE to rise after the image */
#define ICE40_USER_CLOCKS 49 /* clocks after CDONE before the user I/O are live */

/* Reset the FPGA and load the image. Returns enum ice40_result. */
int ice40_configure(const struct ice40_hal *hal, const uint8_t *img, size_t len);

/* Offset of the 0x7EAA997E sync word in the image, or -1. */
long ice40_find_sync(const uint8_t *img, size_t len);

#endif
