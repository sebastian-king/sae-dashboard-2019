"""Read the bus and print decoded values.

Run it against the car over socketcan, or against a virtual bus so the code
can be exercised on a laptop with no CAN hardware attached.
"""
from __future__ import annotations

import argparse
import contextlib
import sys
import time
from typing import Iterator

import can

from .decode import (
    DecodeError,
    ECU_BROADCAST_ID,
    OBD_REQUEST_ID,
    OBD_RESPONSE_ID,
    PID_ENGINE_RPM,
    PID_VEHICLE_SPEED,
    build_obd_request,
    decode_ecu_broadcast,
    decode_engine_rpm,
    decode_vehicle_speed,
)


@contextlib.contextmanager
def open_bus(channel: str, interface: str):
    """Open a bus and always shut it down again.

    The original scripts never closed the bus or joined their reader thread,
    so a Ctrl-C left the socket open and the next run could fail to bind.
    """
    bus = can.interface.Bus(channel=channel, interface=interface)
    try:
        yield bus
    finally:
        bus.shutdown()


DECODERS = {
    PID_ENGINE_RPM: decode_engine_rpm,
    PID_VEHICLE_SPEED: decode_vehicle_speed,
}


def poll_pid(bus, pid: int, timeout: float = 1.0):
    """Send one mode 01 request and wait for its matching response.

    Frames for other PIDs share the 0x7E8 response ID, so anything that does
    not decode is skipped rather than being treated as an answer.
    """
    bus.send(
        can.Message(
            arbitration_id=OBD_REQUEST_ID,
            data=build_obd_request(pid),
            is_extended_id=False,
        )
    )
    decoder = DECODERS[pid]
    # A real bus is never quiet, so waiting for recv() to time out is not a
    # deadline. This one counts down against the clock: the car's own 0x500
    # broadcast alone was enough to keep the old loop waiting for ever.
    deadline = time.monotonic() + timeout
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return None
        message = bus.recv(timeout=remaining)
        if message is None:
            return None
        if message.arbitration_id != OBD_RESPONSE_ID:
            continue
        try:
            return decoder(bytes(message.data))
        except DecodeError:
            continue


def listen_ecu(bus, timeout: float | None = None) -> Iterator:
    """Yield every 0x500 broadcast as it arrives."""
    while True:
        message = bus.recv(timeout=timeout)
        if message is None:
            return
        if message.arbitration_id != ECU_BROADCAST_ID:
            continue
        try:
            yield decode_ecu_broadcast(bytes(message.data))
        except DecodeError:
            continue


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["rpm", "speed", "ecu"])
    parser.add_argument("--channel", default="can0")
    parser.add_argument(
        "--interface",
        default="socketcan",
        help="socketcan on the Pi, virtual to run with no hardware",
    )
    parser.add_argument(
        "--count", type=int, default=0, help="stop after N readings, 0 means never"
    )
    args = parser.parse_args(argv)

    with open_bus(args.channel, args.interface) as bus:
        seen = 0
        if args.mode == "ecu":
            for reading in listen_ecu(bus, timeout=5.0):
                print(
                    f"rpm={reading.rpm:8.2f}  clt={reading.coolant_raw:5d}  "
                    f"tps={reading.throttle_raw:3d}  oilp={reading.oil_pressure_raw:3d}"
                )
                seen += 1
                if args.count and seen >= args.count:
                    break
            if seen == 0:
                print("no 0x500 frames seen", file=sys.stderr)
            return 0

        pid = PID_ENGINE_RPM if args.mode == "rpm" else PID_VEHICLE_SPEED
        unit = "rpm" if args.mode == "rpm" else "km/h"
        while True:
            value = poll_pid(bus, pid)
            if value is None:
                print("no response", file=sys.stderr)
            else:
                print(f"{value} {unit}")
            seen += 1
            if args.count and seen >= args.count:
                return 0


if __name__ == "__main__":
    raise SystemExit(main())
