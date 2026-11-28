#!/usr/bin/env python3
"""BLE link to the implant (firmware in fw/app): uplink stream, downlink commands,
firmware control and status. Needs bleak: `make venv`, then run with .venv/bin/python.

    .venv/bin/python host/ble_link.py --scan                 list nearby implants
    .venv/bin/python host/ble_link.py --status               connect, print status once a second
    .venv/bin/python host/ble_link.py --always-on 1          keep recording without a host connected
    .venv/bin/python host/ble_link.py --reconfigure          reload the FPGA
    .venv/bin/python host/receiver.py --ble --decoder out/decoder.npz   live decoding over BLE

Pairing: the first connection asks the OS to pair; the implant shows the passkey on
its debug log (RTT) and you type it in. After that the bond is kept on both sides.
"""
import argparse
import asyncio
import queue
import struct
import sys
import threading

NAME = "FPGAXON"
SVC = "a3c40000-5b9f-4d7e-9a61-0f8e2c4d7b10"
UPLINK = "a3c40001-5b9f-4d7e-9a61-0f8e2c4d7b10"
DOWNLINK = "a3c40002-5b9f-4d7e-9a61-0f8e2c4d7b10"
CONTROL = "a3c40003-5b9f-4d7e-9a61-0f8e2c4d7b10"
STATUS = "a3c40004-5b9f-4d7e-9a61-0f8e2c4d7b10"

FLAGS = {0x01: "charging", 0x02: "fpga-ok", 0x04: "recording", 0x08: "low-battery", 0x10: "always-on"}
CFG_RESULT = {0: "ok", -1: "SPI error", -2: "CDONE stayed low", -3: "no bitstream"}


def decode_status(b):
    """fw/core/status.h status_encode, 16 bytes little endian."""
    ver, flags, mv, up, dropped, frames, cfg = struct.unpack_from("<BBHIIHb", bytes(b))
    return dict(version=ver, flags=[n for k, n in FLAGS.items() if flags & k], battery_mv=mv, uplink_bytes=up,
                bytes_dropped=dropped, frames_dropped=frames, fpga_config=CFG_RESULT.get(cfg, cfg))


def _bleak():
    try:
        import bleak
    except ImportError:
        raise SystemExit("BLE needs bleak: run make venv, then use .venv/bin/python")
    return bleak


async def find(name=NAME, timeout=8.0):
    bleak = _bleak()
    dev = await bleak.BleakScanner.find_device_by_filter(
        lambda d, ad: (ad.local_name or d.name) == name or SVC in (ad.service_uuids or []), timeout=timeout)
    if dev is None:
        raise SystemExit(f"no implant named {name} found")
    return dev


class Link:
    """Runs the BLE connection in a background thread. Uplink bytes arrive on
    self.rx (a queue of bytes chunks); write() sends downlink command frames."""

    def __init__(self, name=NAME, on_status=None):
        self.rx = queue.Queue()
        self.on_status = on_status
        self._loop = asyncio.new_event_loop()
        self._ready = threading.Event()
        self._client = None
        self._error = None
        self._thread = threading.Thread(target=self._run, args=(name,), daemon=True)
        self._thread.start()
        self._ready.wait(30)
        if self._error:
            raise SystemExit(f"BLE: {self._error}")

    def _run(self, name):
        asyncio.set_event_loop(self._loop)
        try:
            self._loop.run_until_complete(self._connect(name))
        except BaseException as e:  # noqa: BLE001 - reported to the caller
            self._error = e
            self._ready.set()
            return
        self._ready.set()
        self._loop.run_forever()

    async def _connect(self, name):
        bleak = _bleak()
        dev = await find(name)
        self._client = bleak.BleakClient(dev)
        await self._client.connect()
        try:
            await self._client.pair()
        except (NotImplementedError, AttributeError):
            pass                                    # the OS pairs on first encrypted access
        await self._client.start_notify(UPLINK, lambda _, d: self.rx.put(bytes(d)))
        if self.on_status:
            await self._client.start_notify(STATUS, lambda _, d: self.on_status(decode_status(d)))

    def _call(self, coro):
        return asyncio.run_coroutine_threadsafe(coro, self._loop).result(10)

    def write(self, data):
        """Downlink: command frames for the FPGA (packets.write_command etc.)."""
        for i in range(0, len(data), 200):
            self._call(self._client.write_gatt_char(DOWNLINK, data[i:i + 200], response=True))

    def control(self, payload):
        self._call(self._client.write_gatt_char(CONTROL, bytes(payload), response=True))

    def status(self):
        return decode_status(self._call(self._client.read_gatt_char(STATUS)))

    def close(self):
        if self._client:
            self._call(self._client.disconnect())
        self._loop.call_soon_threadsafe(self._loop.stop)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--name", default=NAME)
    ap.add_argument("--scan", action="store_true")
    ap.add_argument("--status", action="store_true")
    ap.add_argument("--always-on", type=int, choices=(0, 1))
    ap.add_argument("--reconfigure", action="store_true")
    args = ap.parse_args()
    if args.scan:
        bleak = _bleak()

        async def scan():
            found = [(d, ad) for d, ad in (await bleak.BleakScanner.discover(timeout=6, return_adv=True)).values()
                     if (ad.local_name or "") == args.name or SVC in (ad.service_uuids or [])]
            for d, ad in found:
                print(f"{d.address}  {ad.local_name}  RSSI {ad.rssi} dBm")
            if not found:
                print(f"no implant named {args.name} advertising nearby")
        asyncio.run(scan())
        return
    link = Link(args.name, on_status=(lambda s: print(s, flush=True)) if args.status else None)
    if args.always_on is not None:
        link.control([2, args.always_on])
    if args.reconfigure:
        link.control([1])
    if args.status:
        print(link.status())
        try:
            threading.Event().wait()
        except KeyboardInterrupt:
            pass
    link.close()


if __name__ == "__main__":
    sys.exit(main())
