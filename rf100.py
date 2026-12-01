"""Fortex RF100 serial diagnostics and temperature monitor."""

import argparse
import csv
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from datetime import datetime


BAUD_RATE = 9600
KNOWN_ADAPTER = (0x067B, 0x23A3)
LINK = b"\x02"
ACK = 0x06


class RF100Error(Exception):
    """The oven or serial adapter could not complete an operation."""


def crc16(data):
    crc = 0xFFFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ (0xA001 if crc & 1 else 0)
    return crc


def frame(payload):
    return payload + crc16(payload).to_bytes(2, "big")


UNLINK = frame(b"\x03\x00\x00")
UNLINK_ACK = frame(bytes((ACK,)))
READ_TEMPERATURE = frame(b"\xA1\x38\x02")
OUTPUT_COMMANDS = {0x34: "Heater output", 0x35: "Fan output", 0x36: "Run enable"}


def temperature_from_reply(reply):
    if len(reply) != 7 or reply[:3] != READ_TEMPERATURE[:3] or frame(reply[:5]) != reply:
        raise RF100Error(f"Invalid temperature reply (length, header or CRC): {reply.hex(' ')}")
    return int.from_bytes(reply[3:5], "big")


@dataclass(frozen=True)
class Port:
    device: str
    description: str
    known_adapter: bool

    @property
    def label(self):
        description = self.description if self.description != self.device else ""
        return f"{self.device}  |  {description}" if description else self.device


def list_ports():
    try:
        from serial.tools import list_ports as serial_ports
    except ImportError as exc:
        raise RF100Error("Install pySerial with: python -m pip install pyserial==3.5") from exc

    detected = [
        Port(port.device, port.description or port.device, (port.vid, port.pid) == KNOWN_ADAPTER)
        for port in serial_ports.comports()
    ]
    return sorted(detected, key=lambda port: (not port.known_adapter, port.device.casefold()))


def auto_port(ports):
    matches = [port for port in ports if port.known_adapter]
    return matches[0] if len(matches) == 1 else None


class Oven:
    """One exclusive RF100 session for monitoring and stopping outputs."""

    def __init__(self, port, *, recover_link=False):
        self.port = port
        self.recover_link = recover_link
        self.connection = None

    def __enter__(self):
        try:
            import serial
        except ImportError as exc:
            raise RF100Error("Install pySerial with: python -m pip install pyserial==3.5") from exc

        try:
            self.connection = serial.Serial(
                port=self.port, baudrate=BAUD_RATE, bytesize=serial.EIGHTBITS,
                parity=serial.PARITY_NONE, stopbits=serial.STOPBITS_ONE,
                timeout=1.25, write_timeout=1, xonxoff=False, rtscts=False, dsrdtr=False,
                exclusive=True if os.name == "posix" else None,
            )
        except OSError as exc:
            raise RF100Error(f"Cannot open {self.port}: {exc}") from exc

        try:
            if self.recover_link:
                try:
                    # During a USB interruption the RF100 can retain its PC session
                    # and ignore Link. Check the existing session before opening a new one.
                    self.temperature()
                    return self
                except RF100Error:
                    self.connection.reset_input_buffer()
            if self._exchange(LINK, 1, "Link") != bytes((ACK,)):
                raise RF100Error("Link reply was not ACK (0x06)")
        except BaseException:
            self.connection.close()
            self.connection = None
            raise
        return self

    def _exchange(self, request, size, operation):
        if self.connection is None:
            raise RF100Error("Open the oven link before sending a request")
        try:
            if self.connection.write(request) != len(request):
                raise RF100Error(f"{operation} write was incomplete")
            reply = self.connection.read(size)
        except OSError as exc:
            raise RF100Error(f"{operation} on {self.port}: {exc}") from exc
        if len(reply) != size:
            raise RF100Error(f"{operation} timed out ({len(reply)} of {size} bytes received)")
        return reply

    def temperature(self):
        return temperature_from_reply(self._exchange(READ_TEMPERATURE, 7, "Temperature query"))

    def stop_outputs(self):
        failures = []
        for operation, name in OUTPUT_COMMANDS.items():
            header = bytes((0xA0, operation, 1))
            try:
                reply = self._exchange(frame(header + b"\x00"), 5, name)
                if reply != frame(header):
                    raise RF100Error(f"{name} returned {reply.hex(' ')}")
            except RF100Error as exc:
                failures.append(str(exc))
        if failures:
            raise RF100Error("The oven did not acknowledge the whole stop sequence. Use its front-panel Stop. "
                             + " / ".join(failures))

    def __exit__(self, error_type, error, traceback):
        try:
            reply = self._exchange(UNLINK, 3, "Unlink")
            if reply != UNLINK_ACK:
                raise RF100Error(f"Unexpected unlink reply: {reply.hex(' ')}")
        except RF100Error as exc:
            if error is None:
                raise
            print(f"{exc}. Serial port released.", file=sys.stderr)
        finally:
            self.connection.close()
            self.connection = None


def decode_capture(path, tshark_path=None):
    """Yield timestamped RF100 exchanges from a target-only USBPcap file."""
    tshark_path = tshark_path or shutil.which("tshark")
    if not tshark_path and os.name == "nt":
        installed = Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "Wireshark/tshark.exe"
        if installed.is_file():
            tshark_path = str(installed)
    if not tshark_path:
        raise RF100Error("TShark was not found. Use --tshark with the path to its executable.")

    display_filter = "usb.transfer_type == 3 && usb.capdata && (usb.endpoint_address == 0x02 || usb.endpoint_address == 0x83)"
    fields = ("frame.number", "frame.time_relative", "usb.bus_id", "usb.device_address", "usb.endpoint_address", "usb.capdata")
    command = [tshark_path, "-n", "-r", str(path), "-Y", display_filter, "-T", "fields"]
    for field in fields:
        command.extend(("-e", field))
    result = subprocess.run(command, capture_output=True, encoding="utf-8", errors="replace")
    if result.returncode:
        raise RF100Error(result.stderr.strip() or "TShark could not read the capture.")

    rows = list(csv.reader(result.stdout.splitlines(), delimiter="\t"))
    if len({(row[2], row[3]) for row in rows}) > 1:
        raise RF100Error("Capture contains multiple USB devices. Export only the RF100 adapter in Wireshark.")

    def exchange(tx, rx):
        number, timestamp, request = tx
        label = "Unknown request"
        if request == LINK:
            label = "Link" + (" ACK" if rx == bytes((ACK,)) else " missing/invalid ACK")
        elif request == UNLINK:
            label = "Unlink" + (" ACK" if rx == UNLINK_ACK else " missing/invalid ACK")
        elif request == READ_TEMPERATURE:
            try:
                label = f"Temperature {temperature_from_reply(rx)} °C"
            except RF100Error:
                label = "Temperature with missing/invalid reply"
        elif len(request) == 6 and request[0] == 0xA0 and frame(request[:4]) == request:
            output = OUTPUT_COMMANDS.get(request[1], f"Output command 0x{request[1]:02X}")
            suffix = "" if rx == frame(request[:3]) else " (missing/invalid ACK)"
            label = f"{output} {request[3]}{suffix}"
        return number, timestamp, request, rx, label

    pending = None
    receive = bytearray()
    for number, timestamp, _, _, endpoint, data in rows:
        packet = bytes.fromhex(data.replace(":", ""))
        if int(endpoint, 16) == 0x02:
            if pending is not None:
                yield exchange(pending, bytes(receive))
            pending = (int(number), float(timestamp), packet)
            receive.clear()
        elif pending is not None:
            receive.extend(packet)
    if pending is not None:
        yield exchange(pending, bytes(receive))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("ports", help="list serial devices")
    read = commands.add_parser("read", help="read temperature without running a heating cycle")
    read.add_argument("--port", help="serial port, for example /dev/ttyUSB0 or COM3")
    read.add_argument("--count", type=int, default=1, help="number of samples, or 0 to keep reading")
    read.add_argument("--csv", action="store_true", help="write CSV to standard output")
    stop = commands.add_parser("stop", help="set heater and fan output to zero and disable PC run mode")
    stop.add_argument("--port", help="serial port, for example /dev/ttyUSB0 or COM3")
    decode = commands.add_parser("decode", help="decode a device-only USBPcap trace with TShark")
    decode.add_argument("capture", type=Path)
    decode.add_argument("--tshark", help="path to the TShark executable")
    decode.add_argument("--temperatures", action="store_true", help="output verified temperature replies as CSV")
    args = parser.parse_args(argv)

    try:
        if args.command == "ports":
            for port in list_ports():
                print(port.label + ("  [matching USB adapter]" if port.known_adapter else ""))
        elif args.command == "decode":
            writer = csv.writer(sys.stdout, lineterminator="\n")
            if args.temperatures:
                writer.writerow(("frame", "capture_elapsed_s", "temperature_c"))
            for number, stamp, tx, rx, label in decode_capture(args.capture, args.tshark):
                if not args.temperatures:
                    print(f"{number:5d}  {stamp:10.3f}s  {tx.hex(' '):22} -> {rx.hex(' '):22}  {label}")
                elif tx == READ_TEMPERATURE:
                    try:
                        temperature = temperature_from_reply(rx)
                    except RF100Error:
                        continue
                    writer.writerow((number, f"{stamp:.6f}", temperature))
        else:
            if args.command == "read" and args.count < 0:
                parser.error("--count must be 0 or greater")
            port = args.port
            if port is None:
                match = auto_port(list_ports())
                if match is None:
                    raise RF100Error("Select a port with --port. Use the ports command to list devices.")
                port = match.device
            with Oven(port, recover_link=args.command == "stop") as oven:
                if args.command == "stop":
                    oven.stop_outputs()
                    print("Oven acknowledged heater 0, fan 0 and run disable.")
                    return 0
                writer = csv.writer(sys.stdout, lineterminator="\n")
                if args.csv:
                    writer.writerow(("timestamp", "temperature_c"))
                count = 0
                while True:
                    temperature = oven.temperature()
                    stamp = datetime.now().astimezone().isoformat(timespec="seconds")
                    if args.csv:
                        writer.writerow((stamp, temperature))
                        sys.stdout.flush()
                    else:
                        print(f"{stamp}  {temperature} °C", flush=True)
                    count += 1
                    if count == args.count and args.count:
                        break
                    time.sleep(1)
    except (RF100Error, OSError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main())
