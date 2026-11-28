#include "board.h"

#include <string.h>
#include <zephyr/device.h>
#include <zephyr/drivers/adc.h>
#include <zephyr/drivers/gpio.h>
#include <zephyr/drivers/spi.h>
#include <zephyr/drivers/uart.h>
#include <zephyr/drivers/watchdog.h>
#include <zephyr/kernel.h>
#include <zephyr/logging/log.h>

#include "ice40_cfg.h"
#include "status.h"

LOG_MODULE_REGISTER(board, LOG_LEVEL_INF);

#define BRD DT_PATH(fpgaxon)

static const struct gpio_dt_spec creset = GPIO_DT_SPEC_GET(BRD, creset_gpios);
static const struct gpio_dt_spec cfg_ss = GPIO_DT_SPEC_GET(BRD, cfg_ss_gpios);
static const struct gpio_dt_spec cdone = GPIO_DT_SPEC_GET(BRD, cdone_gpios);
static const struct gpio_dt_spec fpga_rst = GPIO_DT_SPEC_GET(BRD, fpga_rst_gpios);
static const struct gpio_dt_spec osc_oe = GPIO_DT_SPEC_GET(BRD, osc_oe_gpios);
static const struct gpio_dt_spec chg = GPIO_DT_SPEC_GET(BRD, chg_stat_gpios);
static const struct adc_dt_spec vsense = ADC_DT_SPEC_GET(BRD);

static const struct device *const spi = DEVICE_DT_GET(DT_NODELABEL(spi1));
static const struct device *const uart = DEVICE_DT_GET(DT_NODELABEL(uart0));
static const struct device *const wdt = DEVICE_DT_GET_OR_NULL(DT_NODELABEL(wdt0));
static int wdt_channel = -1;

/* the bitstream, linked in by CMake from syn/build/implant.bin */
static const uint8_t bitstream[] = {
#include "bitstream.inc"
};

/* ------------------------------------------------------------ iCE40 HAL */
static const struct spi_config spi_cfg = {
	.frequency = 8000000,
	.operation = SPI_OP_MODE_MASTER | SPI_WORD_SET(8) | SPI_TRANSFER_MSB | SPI_MODE_CPOL | SPI_MODE_CPHA,
};

static void h_creset(void *c, int lv)
{
	gpio_pin_set_dt(&creset, lv);
}

static void h_ss(void *c, int lv)
{
	gpio_pin_set_dt(&cfg_ss, lv);
}

static int h_spi(void *c, const uint8_t *buf, size_t len)
{
	/* the nRF52832's SPIM DMA reads RAM only and moves at most 255 bytes at a time */
	static uint8_t ram[255];
	while (len) {
		size_t k = len < sizeof(ram) ? len : sizeof(ram);
		memcpy(ram, buf, k);
		const struct spi_buf b = {.buf = ram, .len = k};
		const struct spi_buf_set tx = {.buffers = &b, .count = 1};
		int r = spi_write(spi, &spi_cfg, &tx);
		if (r) {
			return r;
		}
		buf += k;
		len -= k;
	}
	return 0;
}

static int h_cdone(void *c)
{
	return gpio_pin_get_dt(&cdone) > 0;
}

static void h_delay(void *c, uint32_t us)
{
	k_busy_wait(us);
}

static const struct ice40_hal hal = {NULL, h_creset, h_ss, h_spi, h_cdone, h_delay};

int board_configure_fpga(void)
{
	board_record(0);
	int64_t t0 = k_uptime_get();
	int r = ice40_configure(&hal, bitstream, sizeof(bitstream));
	LOG_INF("FPGA configuration: %d (%u bytes, %lld ms)", r, (unsigned)sizeof(bitstream), k_uptime_get() - t0);
	return r;
}

/* ------------------------------------------------------------ UART link to the FPGA */
static struct relay *up;
static uint8_t rx_buf[2][256];
static int rx_next;
static volatile int recording;
static K_SEM_DEFINE(tx_done, 1, 1);

static void uart_cb(const struct device *dev, struct uart_event *evt, void *user)
{
	switch (evt->type) {
	case UART_RX_RDY:
		relay_put(up, evt->data.rx.buf + evt->data.rx.offset, evt->data.rx.len);
		break;
	case UART_RX_BUF_REQUEST:
		uart_rx_buf_rsp(dev, rx_buf[rx_next], sizeof(rx_buf[0]));
		rx_next ^= 1;
		break;
	case UART_RX_DISABLED:
		if (recording) { /* stopped by a line error: start again */
			rx_next = 1;
			uart_rx_enable(dev, rx_buf[0], sizeof(rx_buf[0]), 200);
		}
		break;
	case UART_TX_DONE:
	case UART_TX_ABORTED:
		k_sem_give(&tx_done);
		break;
	default:
		break;
	}
}

int board_downlink(const uint8_t *data, size_t len)
{
	static uint8_t buf[256]; /* UARTE DMA reads RAM only */
	if (len > sizeof(buf)) {
		return -EMSGSIZE;
	}
	if (k_sem_take(&tx_done, K_MSEC(50))) {
		return -EBUSY;
	}
	memcpy(buf, data, len);
	int r = uart_tx(uart, buf, len, 10000);
	if (r) {
		k_sem_give(&tx_done);
	}
	return r;
}

void board_record(int on)
{
	if (on == recording) {
		return;
	}
	if (on) {
		gpio_pin_set_dt(&osc_oe, 1);
		k_msleep(2);                     /* oscillator start-up */
		gpio_pin_set_dt(&fpga_rst, 1);   /* release the core: it initialises the AFE itself */
		recording = 1;
		rx_next = 1;
		uart_rx_enable(uart, rx_buf[0], sizeof(rx_buf[0]), 200);
	} else {
		recording = 0;
		uart_rx_disable(uart);
		gpio_pin_set_dt(&fpga_rst, 0);
		gpio_pin_set_dt(&osc_oe, 0);     /* the FPGA keeps its configuration, without a clock */
	}
	LOG_INF("recording %s", on ? "on" : "off");
}

/* ------------------------------------------------------------ battery and charger */
int board_battery_mv(void)
{
	int16_t sample;
	struct adc_sequence seq = {.buffer = &sample, .buffer_size = sizeof(sample)};
	adc_sequence_init_dt(&vsense, &seq);
	int r = adc_read_dt(&vsense, &seq);
	return r ? r : battery_mv(sample);
}

int board_charging(void)
{
	return gpio_pin_get_dt(&chg) > 0;
}

void board_watchdog_feed(void)
{
	if (wdt && wdt_channel >= 0) {
		wdt_feed(wdt, wdt_channel);
	}
}

int board_init(struct relay *uplink)
{
	up = uplink;
	const struct gpio_dt_spec *outs[] = {&creset, &cfg_ss, &fpga_rst, &osc_oe};
	const int init[] = {1, 1, 0, 0};       /* FPGA in reset, oscillator off */
	for (int i = 0; i < 4; i++) {
		if (!gpio_is_ready_dt(outs[i]) || gpio_pin_configure_dt(outs[i], init[i] ? GPIO_OUTPUT_ACTIVE : GPIO_OUTPUT_INACTIVE)) {
			return -ENODEV;
		}
	}
	if (gpio_pin_configure_dt(&cdone, GPIO_INPUT) || gpio_pin_configure_dt(&chg, GPIO_INPUT)) {
		return -ENODEV;
	}
	if (!device_is_ready(spi) || !device_is_ready(uart) || !adc_is_ready_dt(&vsense) ||
	    adc_channel_setup_dt(&vsense)) {
		return -ENODEV;
	}
	uart_callback_set(uart, uart_cb, NULL);
	if (wdt && device_is_ready(wdt)) {
		struct wdt_timeout_cfg cfg = {.window = {.min = 0, .max = 8000}, .flags = WDT_FLAG_RESET_SOC};
		wdt_channel = wdt_install_timeout(wdt, &cfg);
		if (wdt_channel >= 0) {
			wdt_setup(wdt, WDT_OPT_PAUSE_HALTED_BY_DBG);
		}
	}
	return 0;
}
