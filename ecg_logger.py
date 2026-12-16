"""Polar H10 logger: heart rate + RR intervals, raw ECG and chest accelerometer, battery level.

One Bluetooth connection carries three streams:
  * Standard Heart Rate profile (0x2A37)   -> data/<day>/ecg.csv      t, hr, rr_ms   (per beat)
  * Polar Measurement Data (PMD), ECG      -> data/<day>/ecg_raw.csv  t, uv          (130 Hz)
  * Polar Measurement Data (PMD), ACC      -> data/<day>/acc.csv      t, x, y, z mg  (50 Hz)
Battery level (0x2A19) is logged to data/<day>/device.csv every 10 min.

If the PMD streams can't be started (other strap models, older firmware), logging continues with
heart rate + RR only and a warning is printed.

  python ecg_logger.py --scan
  python ecg_logger.py [--address XX] [--no-raw]
  python ecg_logger.py --simulate
"""
import argparse
import asyncio
import math
import random
import struct
import time

import config
from csvlog import CsvLog

HR_HEADER = ["t", "hr", "rr_ms"]
BATTERY_CHAR = "00002a19-0000-1000-8000-00805f9b34fb"
PMD_CP = "fb005c81-02e7-f387-1cad-8acd2d8df0c8"     # PMD control point
PMD_DATA = "fb005c82-02e7-f387-1cad-8acd2d8df0c8"   # PMD data
ECG_FS, ACC_FS = 130, 50
# start-measurement commands: [0x02, type, (setting, count, value16)...]
#   settings: 0x00 sample rate, 0x01 resolution, 0x02 range
START_ECG = bytearray([0x02, 0x00, 0x00, 0x01, ECG_FS, 0x00, 0x01, 0x01, 0x0E, 0x00])
START_ACC = bytearray([0x02, 0x02, 0x00, 0x01, ACC_FS, 0x00, 0x01, 0x01, 0x10, 0x00, 0x02, 0x01, 0x04, 0x00])
STOP_ECG, STOP_ACC = bytearray([0x03, 0x00]), bytearray([0x03, 0x02])


def parse_hr_measurement(data: bytearray):
    """Decode the 0x2A37 Heart Rate Measurement characteristic -> (hr_bpm, [rr_ms, ...])."""
    flags = data[0]
    if flags & 0x01:
        hr, i = int.from_bytes(data[1:3], "little"), 3
    else:
        hr, i = data[1], 2
    if flags & 0x08:
        i += 2
    rrs = []
    if flags & 0x10:
        while i + 1 < len(data):
            rrs.append(int.from_bytes(data[i:i + 2], "little") / 1024 * 1000)
            i += 2
    return hr, rrs


def parse_pmd(data: bytes):
    """Decode a PMD data frame -> (kind, device_ns_of_last_sample, samples) or None.

    Byte 0: measurement type (0 = ECG, 2 = ACC). Bytes 1-8: device timestamp (ns, uint64) of the
    last sample. Byte 9: frame type. ECG frame type 0: 3-byte signed samples in microvolts.
    ACC frame types 0/1/2: x,y,z as int8/int16/int24 in milli-g.
    """
    if len(data) < 10:
        return None
    kind, ts, ftype = data[0], struct.unpack_from("<Q", data, 1)[0], data[9]
    body = data[10:]
    if kind == 0 and ftype == 0:
        uv = [int.from_bytes(body[i:i + 3], "little", signed=True) for i in range(0, len(body) - 2, 3)]
        return "ecg", ts, uv
    if kind == 2 and ftype in (0, 1, 2):
        w = ftype + 1                        # bytes per axis
        step = 3 * w
        xyz = [tuple(int.from_bytes(body[i + k * w:i + (k + 1) * w], "little", signed=True) for k in range(3))
               for i in range(0, len(body) - step + 1, step)]
        return "acc", ts, xyz
    if kind == 2 and ftype & 0x80:          # delta-compressed ACC (some firmware versions)
        return "acc", ts, decode_delta(body, channels=3, ref_bytes=2)
    return ("unknown", ts, (kind, ftype))


def decode_delta(body: bytes, channels: int, ref_bytes: int):
    """Polar delta-compressed frame: a reference sample, then blocks of
    [bit width (1 byte), sample count (1 byte), bit-packed signed deltas, LSB first]."""
    ref = [int.from_bytes(body[i * ref_bytes:(i + 1) * ref_bytes], "little", signed=True) for i in range(channels)]
    out, pos = [tuple(ref)], channels * ref_bytes
    while pos + 2 <= len(body):
        width, count = body[pos], body[pos + 1]
        pos += 2
        nbits = width * channels * count
        nbytes = (nbits + 7) // 8
        if width == 0 or pos + nbytes > len(body):
            break
        bits = int.from_bytes(body[pos:pos + nbytes], "little")
        pos += nbytes
        for s in range(count):
            vals = []
            for c in range(channels):
                v = (bits >> ((s * channels + c) * width)) & ((1 << width) - 1)
                if v & (1 << (width - 1)):
                    v -= 1 << width
                vals.append(out[-1][c] + v)
            out.append(tuple(vals))
    return out


class PmdWriter:
    """Maps the strap's clock onto the laptop's clock and writes ECG / ACC rows."""

    def __init__(self, ecg_log, acc_log):
        self.ecg_log, self.acc_log = ecg_log, acc_log
        self.offset = {}                    # kind -> host_time - device_time (s)
        self.counts = {"ecg": 0, "acc": 0}
        self.warned = False

    def on_frame(self, data: bytearray):
        parsed = parse_pmd(bytes(data))
        if parsed is None:
            return
        kind, ts, samples = parsed
        if kind == "unknown":
            if not self.warned:
                print(f"[strap] unexpected PMD frame (type, format) = {samples} - ignored")
                self.warned = True
            return
        dev_t = ts / 1e9
        if kind not in self.offset or abs(time.time() - (dev_t + self.offset[kind])) > 2:
            self.offset[kind] = time.time() - dev_t   # (re)align; drift over a session is small
        fs = ECG_FS if kind == "ecg" else ACC_FS
        n, t_last = len(samples), dev_t + self.offset[kind]
        if kind == "ecg":
            self.ecg_log.write_many([[f"{t_last - (n - 1 - i) / fs:.4f}", v] for i, v in enumerate(samples)])
        else:
            self.acc_log.write_many([[f"{t_last - (n - 1 - i) / fs:.4f}", *s] for i, s in enumerate(samples)])
        self.counts[kind] += n


async def scan():
    from bleak import BleakScanner
    devices = await BleakScanner.discover(timeout=10, return_adv=True)
    for d, adv in devices.values():
        hr = "180d" in " ".join(adv.service_uuids).lower()
        print(f"{d.address}  {d.name or '?':30s} rssi={adv.rssi}{'  <-- heart rate service' if hr else ''}")


async def start_pmd(client, writer):
    replies = []
    await client.start_notify(PMD_CP, lambda _, d: replies.append(bytes(d)))
    await client.start_notify(PMD_DATA, lambda _, d: writer.on_frame(d))
    ok = True
    for name, cmd in [("ECG", START_ECG), ("ACC", START_ACC)]:
        replies.clear()
        await client.write_gatt_char(PMD_CP, cmd, response=True)
        await asyncio.sleep(0.6)
        status = replies[-1][3] if replies and len(replies[-1]) > 3 else None
        if status not in (0, None):
            print(f"[strap] {name} stream refused (status {status})")
            ok = False
        else:
            print(f"[strap] {name} stream started")
    return ok


async def run_strap(address, logs, raw):
    from bleak import BleakClient, BleakScanner
    hr_log, ecg_log, acc_log, dev_log = logs
    while True:
        try:
            if address:
                device = await BleakScanner.find_device_by_address(address, timeout=20)
            else:
                device = await BleakScanner.find_device_by_filter(
                    lambda d, ad: bool(d.name) and config.STRAP_NAME.lower() in d.name.lower(), timeout=20)
            if device is None:
                print("[strap] not found - is it wet/on and not connected to your phone? Retrying...")
                continue
            print(f"[strap] connecting to {device.name} ({device.address})")
            disconnected = asyncio.Event()
            async with BleakClient(device, disconnected_callback=lambda c: disconnected.set()) as client:
                n_rr = 0

                def on_hr(_, data: bytearray):
                    nonlocal n_rr
                    t = time.time()
                    hr, rrs = parse_hr_measurement(data)
                    rows = [[f"{t:.3f}", hr, f"{rr:.1f}"] for rr in rrs] or [[f"{t:.3f}", hr, ""]]
                    hr_log.write_many(rows)
                    n_rr += len(rrs)

                await client.start_notify(config.HR_MEASUREMENT_CHAR, on_hr)
                writer = PmdWriter(ecg_log, acc_log)
                if raw:
                    try:
                        await start_pmd(client, writer)
                    except Exception as e:  # noqa: BLE001
                        print(f"[strap] raw ECG/accelerometer unavailable ({e}); continuing with heart rate only")
                print("[strap] streaming. Ctrl-C to stop.")
                last_batt = 0.0
                while not disconnected.is_set():
                    if time.time() - last_batt > 600:
                        try:
                            batt = (await client.read_gatt_char(BATTERY_CHAR))[0]
                            dev_log.write([f"{time.time():.0f}", batt, n_rr, writer.counts["ecg"], writer.counts["acc"]])
                            print(f"[strap] battery {batt}%  |  beats {n_rr}, ECG samples {writer.counts['ecg']}, "
                                  f"ACC samples {writer.counts['acc']}")
                        except Exception:  # noqa: BLE001
                            pass
                        last_batt = time.time()
                    await asyncio.sleep(1)
                print("[strap] disconnected, reconnecting...")
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            print(f"[strap] BLE error: {e}; retrying in 5 s")
            await asyncio.sleep(5)


async def run_simulated(logs):
    """Synthetic streams: RR with breathing modulation, ECG-like spikes at the beats, breathing in ACC."""
    hr_log, ecg_log, acc_log, _ = logs
    start = time.time()
    next_beat, t_ecg, t_acc = start, start, start
    while True:
        now = time.time()
        f = min(1.0, (now - start) / 60 / 50)
        breath = math.sin(2 * math.pi * 0.25 * now)            # 15 breaths/min
        if now >= next_beat:
            rr = random.gauss(900 + 40 * f + 25 * breath, 15)
            hr_log.write([f"{now:.3f}", round(60000 / rr), f"{rr:.1f}"])
            next_beat = now + rr / 1000
        rows = []
        while t_ecg < now:
            phase = (t_ecg - (next_beat - 0.9)) % 0.9
            rows.append([f"{t_ecg:.4f}", int(1200 * math.exp(-(phase / 0.01) ** 2) + random.gauss(0, 20))])
            t_ecg += 1 / ECG_FS
        ecg_log.write_many(rows)
        rows = []
        while t_acc < now:
            b = math.sin(2 * math.pi * 0.25 * t_acc)
            rows.append([f"{t_acc:.4f}", int(random.gauss(0, 3)), int(random.gauss(-1000 + 8 * b, 3)), int(random.gauss(30 * b, 3))])
            t_acc += 1 / ACC_FS
        acc_log.write_many(rows)
        await asyncio.sleep(0.1)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--scan", action="store_true")
    ap.add_argument("--address")
    ap.add_argument("--no-raw", action="store_true", help="heart rate + RR only")
    ap.add_argument("--simulate", action="store_true")
    args = ap.parse_args()
    if args.scan:
        asyncio.run(scan())
        return
    d = config.day_dir()
    logs = (CsvLog(d / "ecg.csv", HR_HEADER), CsvLog(d / "ecg_raw.csv", ["t", "uv"]),
            CsvLog(d / "acc.csv", ["t", "x_mg", "y_mg", "z_mg"]),
            CsvLog(d / "device.csv", ["t", "battery_pct", "beats", "ecg_samples", "acc_samples"]))
    print(f"[strap] logging to {d}")
    try:
        asyncio.run(run_simulated(logs) if args.simulate else run_strap(args.address, logs, not args.no_raw))
    except KeyboardInterrupt:
        pass
    finally:
        for log in logs:
            log.close()


if __name__ == "__main__":
    main()
