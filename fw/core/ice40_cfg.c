#include "ice40_cfg.h"

static const uint8_t zeros[16];

static int clocks(const struct ice40_hal *hal, unsigned n)
{
	/* dummy clocks: whole bytes of zeros, rounded up */
	unsigned bytes = (n + 7) / 8;
	while (bytes) {
		unsigned k = bytes < sizeof(zeros) ? bytes : sizeof(zeros);
		if (hal->spi_write(hal->ctx, zeros, k)) {
			return ICE40_ERR_SPI;
		}
		bytes -= k;
	}
	return ICE40_OK;
}

long ice40_find_sync(const uint8_t *img, size_t len)
{
	for (size_t i = 0; i + 4 <= len; i++) {
		if (img[i] == 0x7E && img[i + 1] == 0xAA && img[i + 2] == 0x99 && img[i + 3] == 0x7E) {
			return (long)i;
		}
	}
	return -1;
}

int ice40_configure(const struct ice40_hal *hal, const uint8_t *img, size_t len)
{
	if (ice40_find_sync(img, len) < 0) {
		return ICE40_ERR_IMAGE;
	}
	/* reset with SPI_SS low: the FPGA comes out of reset as SPI peripheral */
	hal->ss(hal->ctx, 0);
	hal->creset(hal->ctx, 0);
	hal->delay_us(hal->ctx, ICE40_RESET_US);
	hal->creset(hal->ctx, 1);
	hal->delay_us(hal->ctx, ICE40_CLEAR_US);

	/* 8 dummy clocks with SPI_SS high, then the whole image with SPI_SS low */
	hal->ss(hal->ctx, 1);
	if (clocks(hal, 8)) {
		return ICE40_ERR_SPI;
	}
	hal->ss(hal->ctx, 0);
	if (hal->spi_write(hal->ctx, img, len)) {
		return ICE40_ERR_SPI;
	}
	hal->ss(hal->ctx, 1);

	/* up to 100 clocks for CDONE, then 49 more to release the user I/O */
	for (unsigned n = 0; n < ICE40_CDONE_CLOCKS && !hal->cdone(hal->ctx); n += 8) {
		if (clocks(hal, 8)) {
			return ICE40_ERR_SPI;
		}
	}
	if (!hal->cdone(hal->ctx)) {
		return ICE40_ERR_NO_CDONE;
	}
	if (clocks(hal, ICE40_USER_CLOCKS)) {
		return ICE40_ERR_SPI;
	}
	return ICE40_OK;
}
