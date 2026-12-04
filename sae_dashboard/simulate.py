"""A stand-in for the car.

Answers OBD-II requests and emits 0x500 broadcasts on a virtual bus, so the
monitor can be run and tested end to end with no CAN hardware present.
"""
from __future__ import annotations

import threading

import can

from .decode import (
    ECU_BROADCAST_ID,
    OBD_REQUEST_ID,
    OBD_RESPONSE_ID,
    PID_ENGINE_RPM,
    PID_VEHICLE_SPEED,
    POSITIVE_RESPONSE,
)


def obd_response_frame(pid: int, data_bytes: bytes) -> bytes:
    body = bytes([len(data_bytes) + 2, POSITIVE_RESPONSE, pid]) + data_bytes
    return body + bytes(8 - len(body))


def ecu_frame(rpm: float, coolant: int, throttle: int, oil_pressure: int) -> bytes:
    return (
        int(rpm * 4).to_bytes(2, "little")
        + coolant.to_bytes(2, "little")
        + bytes([throttle, oil_pressure])
        + bytes(2)
    )


class FakeCar:
    """Replies to requests on a bus until it is stopped.

    Deliberately also answers a PID the dashboard never asks for, so the
    monitor's habit of skipping frames it did not request gets exercised.
    """

    def __init__(self, bus, rpm: float = 3500.0, speed_kph: int = 60):
        self.bus = bus
        self.rpm = rpm
        self.speed_kph = speed_kph
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def start(self) -> "FakeCar":
        self._thread.start()
        return self

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(timeout=2.0)

    def __enter__(self) -> "FakeCar":
        return self.start()

    def __exit__(self, *exc) -> None:
        self.stop()

    def _send(self, arbitration_id: int, data: bytes) -> None:
        self.bus.send(
            can.Message(arbitration_id=arbitration_id, data=data, is_extended_id=False)
        )

    def _run(self) -> None:
        while not self._stop.is_set():
            message = self.bus.recv(timeout=0.1)
            if message is None or message.arbitration_id != OBD_REQUEST_ID:
                continue
            pid = message.data[2]
            # Noise first: a frame for a PID nobody asked about. Two data
            # bytes, the same as an rpm reply, so the length check cannot
            # stand in for the PID check and hide its removal.
            self._send(OBD_RESPONSE_ID, obd_response_frame(0x10, bytes([0x01, 0x90])))
            if pid == PID_ENGINE_RPM:
                self._send(
                    OBD_RESPONSE_ID,
                    obd_response_frame(pid, int(self.rpm * 4).to_bytes(2, "big")),
                )
            elif pid == PID_VEHICLE_SPEED:
                self._send(
                    OBD_RESPONSE_ID, obd_response_frame(pid, bytes([self.speed_kph]))
                )

    def send_raw(self, arbitration_id: int, data: bytes) -> None:
        """Put an arbitrary frame on the bus, for tests that need a decoy."""
        self._send(arbitration_id, data)

    def broadcast(self, coolant: int = 85, throttle: int = 42, oil_pressure: int = 60):
        self._send(
            ECU_BROADCAST_ID, ecu_frame(self.rpm, coolant, throttle, oil_pressure)
        )
