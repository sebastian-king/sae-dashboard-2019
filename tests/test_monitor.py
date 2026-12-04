"""End-to-end tests over a virtual bus, so they need no CAN hardware."""
import can
import pytest

from sae_dashboard.decode import OBD_RESPONSE_ID, PID_ENGINE_RPM, PID_VEHICLE_SPEED
from sae_dashboard.monitor import listen_ecu, open_bus, poll_pid
from sae_dashboard.simulate import FakeCar, obd_response_frame


@pytest.fixture
def bus():
    with open_bus("test", "virtual") as b:
        yield b


@pytest.fixture
def car(bus):
    # A second handle on the same virtual channel, which is how python-can
    # models two nodes sharing a bus.
    with open_bus("test", "virtual") as car_bus, FakeCar(car_bus) as c:
        yield c


def test_polling_rpm_gets_the_cars_value(bus, car):
    car.rpm = 4200.0
    assert poll_pid(bus, PID_ENGINE_RPM, timeout=2.0) == 4200.0


def test_polling_speed_gets_the_cars_value(bus, car):
    car.speed_kph = 88
    assert poll_pid(bus, PID_VEHICLE_SPEED, timeout=2.0) == 88


def test_unrelated_pid_traffic_is_skipped(bus, car):
    # FakeCar answers an unrequested PID 0x05 before every real reply. The
    # original scripts would have decoded that as the reading.
    car.rpm = 1500.0
    assert poll_pid(bus, PID_ENGINE_RPM, timeout=2.0) == 1500.0


def test_poll_returns_none_when_nothing_answers(bus):
    assert poll_pid(bus, PID_ENGINE_RPM, timeout=0.3) is None


def test_undecodable_frames_do_not_stop_the_poll(bus, car):
    # A runt frame on the response ID should be stepped over, not crash.
    bus.send(
        can.Message(arbitration_id=OBD_RESPONSE_ID, data=bytes([1]), is_extended_id=False)
    )
    car.rpm = 2000.0
    assert poll_pid(bus, PID_ENGINE_RPM, timeout=2.0) == 2000.0


def test_ecu_broadcast_round_trips(bus, car):
    car.rpm = 6500.0
    car.broadcast(coolant=91, throttle=77, oil_pressure=55)
    reading = next(listen_ecu(bus, timeout=2.0))
    assert reading.rpm == 6500.0
    assert reading.coolant_raw == 91
    assert reading.throttle_raw == 77
    assert reading.oil_pressure_raw == 55


def test_listen_stops_on_a_silent_bus(bus):
    assert list(listen_ecu(bus, timeout=0.2)) == []


def test_bus_is_closed_on_the_way_out():
    with open_bus("teardown", "virtual") as b:
        pass
    # python-can marks a shut-down bus, and sending on it must not succeed.
    with pytest.raises(Exception):
        b.send(can.Message(arbitration_id=0x1, data=bytes(8), is_extended_id=False))


class TestArbitrationIdFiltering:
    """The ID filters, which no test reached before.

    This matters on the car: a 0x500 frame passes the mode check whenever
    the rpm high byte happens to be 0x41, and the PID check whenever the
    coolant low byte is 0x0C. Without the ID filter it would be read as rpm.
    """

    def test_a_frame_on_another_id_is_not_read_as_a_reply(self, bus, car):
        car.rpm = 1500.0
        # Bytes chosen so this 0x500 frame would pass both the mode and the
        # PID check: only the ID filter rejects it. It decodes to 1726.0.
        car.send_raw(0x500, bytes([0x04, 0x41, 0x0C, 0x1A, 0xF8, 0, 0, 0]))
        assert poll_pid(bus, PID_ENGINE_RPM, timeout=2.0) == 1500.0

    def test_listen_ecu_ignores_obd_traffic(self, bus, car):
        car.rpm = 6500.0
        car.send_raw(OBD_RESPONSE_ID, bytes([0x04, 0x41, 0x0C, 0x0F, 0xA0, 0, 0, 0]))
        car.broadcast(coolant=91, throttle=77, oil_pressure=55)
        assert next(listen_ecu(bus, timeout=2.0)).coolant_raw == 91
