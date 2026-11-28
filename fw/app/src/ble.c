#include "ble.h"

#include <string.h>
#include <zephyr/bluetooth/bluetooth.h>
#include <zephyr/bluetooth/conn.h>
#include <zephyr/bluetooth/gatt.h>
#include <zephyr/bluetooth/uuid.h>
#include <zephyr/kernel.h>
#include <zephyr/logging/log.h>
#include <zephyr/settings/settings.h>

#include "board.h"

LOG_MODULE_REGISTER(ble, LOG_LEVEL_INF);

/* a3c40000-5b9f-4d7e-9a61-0f8e2c4d7b10 and its characteristics ...01 to ...04 */
#define UUID_BASE(n) BT_UUID_128_ENCODE(0xa3c40000 + (n), 0x5b9f, 0x4d7e, 0x9a61, 0x0f8e2c4d7b10)
static const struct bt_uuid_128 svc_uuid = BT_UUID_INIT_128(UUID_BASE(0));
static const struct bt_uuid_128 up_uuid = BT_UUID_INIT_128(UUID_BASE(1));
static const struct bt_uuid_128 down_uuid = BT_UUID_INIT_128(UUID_BASE(2));
static const struct bt_uuid_128 ctrl_uuid = BT_UUID_INIT_128(UUID_BASE(3));
static const struct bt_uuid_128 stat_uuid = BT_UUID_INIT_128(UUID_BASE(4));

static struct relay *up;
static ctrl_handler_t ctrl_cb;
static struct bt_conn *conn;
static volatile int up_on, stat_on, secure;
static uint8_t last_status[STATUS_LEN];

static ssize_t on_down(struct bt_conn *c, const struct bt_gatt_attr *a, const void *buf, uint16_t len,
		       uint16_t off, uint8_t flags)
{
	int r = board_downlink(buf, len);
	return r ? BT_GATT_ERR(BT_ATT_ERR_UNLIKELY) : len;
}

static ssize_t on_ctrl(struct bt_conn *c, const struct bt_gatt_attr *a, const void *buf, uint16_t len,
		       uint16_t off, uint8_t flags)
{
	struct ctrl cmd = ctrl_parse(buf, len);
	if (cmd.cmd == CTRL_BAD) {
		return BT_GATT_ERR(BT_ATT_ERR_VALUE_NOT_ALLOWED);
	}
	ctrl_cb(cmd);
	return len;
}

static ssize_t on_stat_read(struct bt_conn *c, const struct bt_gatt_attr *a, void *buf, uint16_t len, uint16_t off)
{
	return bt_gatt_attr_read(c, a, buf, len, off, last_status, sizeof(last_status));
}

static void up_ccc(const struct bt_gatt_attr *a, uint16_t v)
{
	up_on = v == BT_GATT_CCC_NOTIFY;
}

static void stat_ccc(const struct bt_gatt_attr *a, uint16_t v)
{
	stat_on = v == BT_GATT_CCC_NOTIFY;
}

#define P_R (BT_GATT_PERM_READ_AUTHEN)
#define P_W (BT_GATT_PERM_WRITE_AUTHEN)

BT_GATT_SERVICE_DEFINE(fpgaxon_svc,
	BT_GATT_PRIMARY_SERVICE(&svc_uuid),
	BT_GATT_CHARACTERISTIC(&up_uuid.uuid, BT_GATT_CHRC_NOTIFY, BT_GATT_PERM_NONE, NULL, NULL, NULL),
	BT_GATT_CCC(up_ccc, P_R | P_W),
	BT_GATT_CHARACTERISTIC(&down_uuid.uuid, BT_GATT_CHRC_WRITE | BT_GATT_CHRC_WRITE_WITHOUT_RESP, P_W, NULL, on_down,
			       NULL),
	BT_GATT_CHARACTERISTIC(&ctrl_uuid.uuid, BT_GATT_CHRC_WRITE, P_W, NULL, on_ctrl, NULL),
	BT_GATT_CHARACTERISTIC(&stat_uuid.uuid, BT_GATT_CHRC_READ | BT_GATT_CHRC_NOTIFY, P_R, on_stat_read, NULL, NULL),
	BT_GATT_CCC(stat_ccc, P_R | P_W),
);

/* attrs: 0 service, 1-2 uplink (decl, value), 3 its CCC, 4-5 downlink, 6-7 control,
 * 8-9 status, 10 its CCC */
#define UP_ATTR (&fpgaxon_svc.attrs[2])
#define STAT_ATTR (&fpgaxon_svc.attrs[9])

static const struct bt_data ad[] = {
	BT_DATA_BYTES(BT_DATA_FLAGS, (BT_LE_AD_GENERAL | BT_LE_AD_NO_BREDR)),
	BT_DATA_BYTES(BT_DATA_UUID128_ALL, UUID_BASE(0)),
};
static const struct bt_data sd[] = {
	BT_DATA(BT_DATA_NAME_COMPLETE, CONFIG_BT_DEVICE_NAME, sizeof(CONFIG_BT_DEVICE_NAME) - 1),
};

static void advertise(struct k_work *w)
{
	int r = bt_le_adv_start(BT_LE_ADV_CONN_FAST_2, ad, ARRAY_SIZE(ad), sd, ARRAY_SIZE(sd));
	if (r && r != -EALREADY) {
		LOG_ERR("advertising failed: %d", r);
	}
}
static K_WORK_DEFINE(adv_work, advertise);

static void connected(struct bt_conn *c, uint8_t err)
{
	if (err) {
		return;
	}
	conn = bt_conn_ref(c);
	secure = 0;
	/* fast link for the 26 kB/s stream: 2M PHY, long packets, 7.5-15 ms interval */
	bt_conn_le_phy_update(c, BT_CONN_LE_PHY_PARAM_2M);
	bt_conn_le_data_len_update(c, BT_LE_DATA_LEN_PARAM_MAX);
	struct bt_le_conn_param p = BT_LE_CONN_PARAM_INIT(6, 12, 0, 400);
	bt_conn_le_param_update(c, &p);
	if (bt_conn_set_security(c, BT_SECURITY_L4)) {
		bt_conn_disconnect(c, BT_HCI_ERR_AUTH_FAIL);
	}
	LOG_INF("connected");
}

static void disconnected(struct bt_conn *c, uint8_t reason)
{
	if (conn) {
		bt_conn_unref(conn);
		conn = NULL;
	}
	up_on = stat_on = secure = 0;
	LOG_INF("disconnected (0x%02x)", reason);
	k_work_submit(&adv_work);
}

static void security_changed(struct bt_conn *c, bt_security_t level, enum bt_security_err err)
{
	secure = !err && level >= BT_SECURITY_L4;
	if (!secure) {
		bt_conn_disconnect(c, BT_HCI_ERR_AUTH_FAIL);
	}
}

static void mtu_done(struct bt_conn *c, uint8_t err, struct bt_gatt_exchange_params *p)
{
	LOG_INF("MTU %u", bt_gatt_get_mtu(c));
}
static struct bt_gatt_exchange_params mtu_params = {.func = mtu_done};

BT_CONN_CB_DEFINE(conn_cbs) = {
	.connected = connected,
	.disconnected = disconnected,
	.security_changed = security_changed,
};

/* No display or keyboard on an implant: during development the passkey is shown on
 * the debug log (RTT) and typed into the host. A product needs out-of-band pairing. */
static void passkey_display(struct bt_conn *c, unsigned int passkey)
{
	LOG_WRN("pairing passkey %06u", passkey);
}

static void pairing_cancel(struct bt_conn *c)
{
	LOG_WRN("pairing cancelled");
}

static const struct bt_conn_auth_cb auth = {
	.passkey_display = passkey_display,
	.cancel = pairing_cancel,
};

int ble_connected(void)
{
	return conn && secure;
}

size_t ble_pump(void)
{
	if (!ble_connected() || !up_on) {
		return 0;
	}
	static int mtu_asked;
	if (!mtu_asked) {
		mtu_asked = !bt_gatt_exchange_mtu(conn, &mtu_params);
	}
	uint16_t room = bt_gatt_get_mtu(conn) - 3;
	uint8_t chunk[244];
	size_t total = 0;
	for (;;) {
		size_t n = relay_peek(up, chunk, room < sizeof(chunk) ? room : sizeof(chunk));
		if (!n) {
			break;
		}
		int r = bt_gatt_notify(conn, UP_ATTR, chunk, n);
		if (r) {          /* no buffer free: try again on the next call */
			break;
		}
		relay_consume(up, n);
		total += n;
	}
	return total;
}

void ble_status(const uint8_t s[STATUS_LEN])
{
	memcpy(last_status, s, STATUS_LEN);
	if (ble_connected() && stat_on) {
		bt_gatt_notify(conn, STAT_ATTR, last_status, STATUS_LEN);
	}
}

int ble_init(struct relay *uplink, ctrl_handler_t on_ctrl_cb)
{
	up = uplink;
	ctrl_cb = on_ctrl_cb;
	bt_conn_auth_cb_register(&auth);
	int r = bt_enable(NULL);
	if (r) {
		return r;
	}
	settings_load();
	k_work_submit(&adv_work);
	return 0;
}
