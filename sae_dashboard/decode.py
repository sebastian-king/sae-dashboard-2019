"""Frame decoders for the dashboard.

Every function here takes raw CAN payload bytes and returns a value. Nothing
in this module touches a bus, so the decoding is testable off the car.

Two different things arrive on the bus:

* OBD-II request/response on 0x7DF/0x7E8, which is the ISO 15031-5 standard
  and documented publicly.
* A broadcast frame the ECU emits on 0x500, which is not a standard frame.
  Its layout was read off the wire during testing.
"""
from __future__ import annotations

from dataclasses import dataclass

OBD_REQUEST_ID = 0x7DF
OBD_RESPONSE_ID = 0x7E8
ECU_BROADCAST_ID = 0x500

PID_ENGINE_RPM = 0x0C
PID_VEHICLE_SPEED = 0x0D

# Mode 01 is "show current data". A positive response adds 0x40 to the mode.
MODE_CURRENT_DATA = 0x01
POSITIVE_RESPONSE = MODE_CURRENT_DATA + 0x40


class DecodeError(ValueError):
    """Raised when a payload is not the frame the caller asked for."""


def build_obd_request(pid: int) -> bytes:
    """The 8-byte payload that asks for one mode 01 PID.

    Byte 0 is the number of additional data bytes, which is 2 here: the mode
    and the PID. The rest is padding.
    """
    return bytes([2, MODE_CURRENT_DATA, pid, 0, 0, 0, 0, 0])


def _obd_payload(data: bytes, pid: int, data_bytes: int) -> bytes:
    """Validate a mode 01 response and return just its data bytes.

    The original scripts read fixed offsets without checking what had come
    back. On a quiet bench that works. On a live bus the ECU answers other
    requests on the same response ID, so a frame for a different PID would be
    decoded as though it were this one.
    """
    if len(data) < 3:
        raise DecodeError(f"response too short: {len(data)} bytes")
    length, mode, echoed_pid = data[0], data[1], data[2]
    if mode != POSITIVE_RESPONSE:
        raise DecodeError(f"not a mode 01 positive response: mode 0x{mode:02X}")
    if echoed_pid != pid:
        raise DecodeError(
            f"response is for PID 0x{echoed_pid:02X}, expected 0x{pid:02X}"
        )
    # length counts the mode and PID bytes as well as the data itself.
    if length < data_bytes + 2:
        raise DecodeError(f"length byte {length} too small for PID 0x{pid:02X}")
    payload = data[3:3 + data_bytes]
    if len(payload) < data_bytes:
        raise DecodeError(
            f"truncated: need {data_bytes} data bytes, got {len(payload)}"
        )
    return payload


def decode_engine_rpm(data: bytes) -> float:
    """Engine speed in rpm from a PID 0x0C response.

    The two data bytes are a big-endian count of quarter-revolutions, so the
    pair is divided by 4 and the result has a quarter-rpm resolution.
    """
    a, b = _obd_payload(data, PID_ENGINE_RPM, 2)
    return ((a << 8) | b) / 4.0


def decode_vehicle_speed(data: bytes) -> int:
    """Road speed in km/h from a PID 0x0D response.

    One unsigned byte, already in km/h, so there is no scaling to apply.
    """
    (a,) = _obd_payload(data, PID_VEHICLE_SPEED, 1)
    return a


@dataclass(frozen=True)
class EcuBroadcast:
    """One 0x500 frame.

    rpm is scaled. The other three are the raw byte values the ECU sends: the
    scaling for them was never confirmed against a datasheet, so they are
    reported as-is rather than converted into units that might be wrong.
    """

    rpm: float
    coolant_raw: int
    throttle_raw: int
    oil_pressure_raw: int


def decode_ecu_broadcast(data: bytes) -> EcuBroadcast:
    """Decode the ECU's own broadcast frame on 0x500.

    Unlike the OBD-II frames this one is little-endian and carries no mode or
    PID to check against, so the only validation possible is the length.
    """
    if len(data) < 6:
        raise DecodeError(f"0x500 frame too short: {len(data)} bytes, need 6")
    rpm = int.from_bytes(data[0:2], "little") / 4.0
    coolant = int.from_bytes(data[2:4], "little")
    return EcuBroadcast(
        rpm=rpm,
        coolant_raw=coolant,
        throttle_raw=data[4],
        oil_pressure_raw=data[5],
    )
