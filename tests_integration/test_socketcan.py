"""Integration tests over a real SocketCAN interface.

The unit suite runs on python-can's virtual bus, which is a Python object
and never touches the kernel. These run against `vcan0`, the kernel's
virtual CAN driver, through the same socketcan backend the Pi uses with a
PiCAN2. That covers the parts a Python fake cannot: the socket itself, the
frame actually being serialised onto a CAN interface, and the DLC.

Skipped unless vcan0 exists, so a laptop without it still runs the suite.
"""
import socket
import subprocess
import threading
import time

import can
import pytest

from sae_dashboard.decode import (
    ECU_BROADCAST_ID,
    OBD_RESPONSE_ID,
    PID_ENGINE_RPM,
    PID_VEHICLE_SPEED,
)
from sae_dashboard.monitor import listen_ecu, open_bus, poll_pid
from sae_dashboard.simulate import FakeCar

CHANNEL = "vcan0"


def vcan_present() -> bool:
    try:
        out = subprocess.run(
            ["ip", "-brief", "link", "show", CHANNEL],
            capture_output=True, text=True, timeout=5,
        )
        return out.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


pytestmark = pytest.mark.skipif(
    not vcan_present(), reason=f"{CHANNEL} not present; see the CI workflow"
)


@pytest.fixture
def bus():
    with open_bus(CHANNEL, "socketcan") as b:
        yield b


@pytest.fixture
def car(bus):
    with open_bus(CHANNEL, "socketcan") as car_bus, FakeCar(car_bus) as c:
        yield c


def test_the_socketcan_backend_opens_at_all(bus):
    # If the interface or the backend is wrong this is the test that says so,
    # rather than every other test timing out.
    assert bus.channel_info


def test_rpm_round_trips_over_a_real_can_interface(bus, car):
    car.rpm = 4200.0
    assert poll_pid(bus, PID_ENGINE_RPM, timeout=5.0) == 4200.0


def test_speed_round_trips_over_a_real_can_interface(bus, car):
    car.speed_kph = 88
    assert poll_pid(bus, PID_VEHICLE_SPEED, timeout=5.0) == 88


def test_the_ecu_broadcast_round_trips(bus, car):
    car.rpm = 6500.0
    car.broadcast(coolant=91, throttle=77, oil_pressure=55)
    reading = next(listen_ecu(bus, timeout=5.0))
    assert (reading.rpm, reading.coolant_raw) == (6500.0, 91)


def test_frames_carry_the_dlc_the_standard_expects(bus, car):
    # A real CAN frame has a DLC. The virtual bus never checks it, so this
    # is the first thing that would catch a short request going out.
    car.rpm = 1000.0
    poll_pid(bus, PID_ENGINE_RPM, timeout=5.0)
    seen = []
    deadline = time.monotonic() + 2.0
    poll_pid(bus, PID_ENGINE_RPM, timeout=2.0)
    while time.monotonic() < deadline:
        message = bus.recv(timeout=0.2)
        if message is None:
            break
        seen.append(message)
    assert all(m.dlc == 8 for m in seen if m.arbitration_id == OBD_RESPONSE_ID)


def test_a_silent_bus_times_out_instead_of_hanging(bus):
    # The bug this guards: the old loop never decremented its deadline, so
    # on a bus with other traffic it waited for ever. Here the ECU never
    # answers but the 0x500 broadcast keeps arriving.
    stop = threading.Event()

    def noise():
        with open_bus(CHANNEL, "socketcan") as other:
            while not stop.is_set():
                other.send(
                    can.Message(
                        arbitration_id=ECU_BROADCAST_ID,
                        data=bytes(8),
                        is_extended_id=False,
                    )
                )
                time.sleep(0.01)

    thread = threading.Thread(target=noise, daemon=True)
    thread.start()
    try:
        started = time.monotonic()
        assert poll_pid(bus, PID_ENGINE_RPM, timeout=1.0) is None
        assert time.monotonic() - started < 5.0
    finally:
        stop.set()
        thread.join(timeout=2.0)
