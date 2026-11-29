"""Log heart rate + RR intervals from a BLE chest strap to data/<day>/ecg.csv.

Uses the standard Bluetooth Heart Rate profile, which almost every strap supports
(Polar H9/H10, Garmin HRM-Dual, Wahoo TICKR, Coospo...). RR intervals are what
we need for HRV.

  python ecg_logger.py --scan          # list nearby BLE devices
  python ecg_logger.py                 # connect to first device whose name contains STRAP_NAME
  python ecg_logger.py --address XX    # connect by address (macOS shows a UUID)
  python ecg_logger.py --simulate      # fake data for testing without a strap
"""
import argparse
import asyncio
import random
import time

import config
from csvlog import CsvLog

HEADER = ["t", "hr", "rr_ms"]


def parse_hr_measurement(data: bytearray):
    """Decode the 0x2A37 Heart Rate Measurement characteristic -> (hr_bpm, [rr_ms, ...])."""
    flags = data[0]
    if flags & 0x01:
        hr, i = int.from_bytes(data[1:3], "little"), 3
    else:
        hr, i = data[1], 2
    if flags & 0x08:          # energy expended present
        i += 2
    rrs = []
    if flags & 0x10:          # RR intervals present, units of 1/1024 s
        while i + 1 < len(data):
            rrs.append(int.from_bytes(data[i:i + 2], "little") / 1024 * 1000)
            i += 2
    return hr, rrs


async def scan():
    from bleak import BleakScanner
    devices = await BleakScanner.discover(timeout=10, return_adv=True)
    for d, adv in devices.values():
        hr = "180d" in " ".join(adv.service_uuids).lower()
        print(f"{d.address}  {d.name or '?':30s} rssi={adv.rssi}{'  <-- heart rate service' if hr else ''}")


async def run_strap(address: str | None, log: CsvLog):
    from bleak import BleakClient, BleakScanner
    while True:  # reconnect loop: straps drop out if you stand up / lose skin contact
        try:
            if address:
                device = await BleakScanner.find_device_by_address(address, timeout=20)
            else:
                device = await BleakScanner.find_device_by_filter(
                    lambda d, ad: bool(d.name) and config.STRAP_NAME.lower() in d.name.lower(), timeout=20)
            if device is None:
                print("Strap not found - is it wet/on and not connected to your phone? Retrying...")
                continue
            print(f"Connecting to {device.name} ({device.address})")
            disconnected = asyncio.Event()
            async with BleakClient(device, disconnected_callback=lambda c: disconnected.set()) as client:
                n_rr = 0

                def on_data(_, data: bytearray):
                    nonlocal n_rr
                    t = time.time()
                    hr, rrs = parse_hr_measurement(data)
                    if not rrs:
                        log.write([f"{t:.3f}", hr, ""])
                    for rr in rrs:
                        log.write([f"{t:.3f}", hr, f"{rr:.1f}"])
                        n_rr += 1

                await client.start_notify(config.HR_MEASUREMENT_CHAR, on_data)
                print("Streaming. Ctrl-C to stop.")
                await asyncio.sleep(15)
                if n_rr == 0:
                    print("WARNING: no RR intervals received - this strap may only send HR, so HRV won't work.")
                await disconnected.wait()
                print("Disconnected, reconnecting...")
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            print(f"BLE error: {e}; retrying in 5 s")
            await asyncio.sleep(5)


async def run_simulated(log: CsvLog, speed: float = 1.0):
    """Synthetic RR stream: HR slowly rises and HRV slowly falls, i.e. 'getting tired'."""
    start = time.time()
    while True:
        mins = (time.time() - start) / 60 * speed
        fatigue = min(1.0, mins / 90)
        mean_rr = 850 - 120 * fatigue
        sd = 45 - 25 * fatigue
        rr = random.gauss(mean_rr, sd)
        log.write([f"{time.time():.3f}", round(60000 / rr), f"{rr:.1f}"])
        await asyncio.sleep(rr / 1000 / speed)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--scan", action="store_true")
    ap.add_argument("--address")
    ap.add_argument("--simulate", action="store_true")
    args = ap.parse_args()
    if args.scan:
        asyncio.run(scan())
        return
    path = config.day_dir() / "ecg.csv"
    log = CsvLog(path, HEADER)
    print(f"Logging to {path}")
    try:
        asyncio.run(run_simulated(log) if args.simulate else run_strap(args.address, log))
    except KeyboardInterrupt:
        pass
    finally:
        log.close()


if __name__ == "__main__":
    main()
