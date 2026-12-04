import pytest

from sae_dashboard.decode import (
    DecodeError,
    EcuBroadcast,
    PID_ENGINE_RPM,
    PID_VEHICLE_SPEED,
    build_obd_request,
    decode_ecu_broadcast,
    decode_engine_rpm,
    decode_vehicle_speed,
)


def obd_response(pid, *data_bytes):
    """A mode 01 positive response, padded to the 8 bytes a CAN frame carries."""
    body = bytes([len(data_bytes) + 2, 0x41, pid, *data_bytes])
    return body + bytes(8 - len(body))


class TestRequest:
    def test_rpm_request_matches_the_bytes_the_car_expects(self):
        assert build_obd_request(PID_ENGINE_RPM) == bytes([2, 1, 0x0C, 0, 0, 0, 0, 0])

    def test_speed_request_matches_the_bytes_the_car_expects(self):
        assert build_obd_request(PID_VEHICLE_SPEED) == bytes([2, 1, 0x0D, 0, 0, 0, 0, 0])


class TestEngineRpm:
    @pytest.mark.parametrize(
        "a,b,expected",
        [
            (0x00, 0x00, 0.0),
            (0x0F, 0xA0, 1000.0),    # 4000 quarter-revs
            (0x1A, 0xF8, 1726.0),
            (0x7D, 0x00, 8000.0),    # near the limiter on the SAE engine
            (0xFF, 0xFF, 16383.75),  # full scale, and the quarter-rpm step
        ],
    )
    def test_decodes_known_values(self, a, b, expected):
        assert decode_engine_rpm(obd_response(PID_ENGINE_RPM, a, b)) == expected

    def test_resolution_is_a_quarter_of_an_rpm(self):
        assert decode_engine_rpm(obd_response(PID_ENGINE_RPM, 0x00, 0x01)) == 0.25

    def test_is_big_endian_not_little(self):
        # 0x0FA0 is 1000 rpm; byte-swapped it would be 0xA00F, a wildly
        # different number. This is the pair that catches an endianness flip.
        assert decode_engine_rpm(obd_response(PID_ENGINE_RPM, 0x0F, 0xA0)) == 1000.0
        assert decode_engine_rpm(obd_response(PID_ENGINE_RPM, 0xA0, 0x0F)) == 10243.75

    def test_rejects_a_response_for_a_different_pid(self):
        # The bug the original scripts had: a speed response arriving on the
        # same 0x7E8 ID was decoded as though it were rpm.
        with pytest.raises(DecodeError, match="PID 0x0D"):
            decode_engine_rpm(obd_response(PID_VEHICLE_SPEED, 0x50))

    def test_rejects_a_negative_response(self):
        with pytest.raises(DecodeError, match="mode 0x7F"):
            decode_engine_rpm(bytes([3, 0x7F, 0x01, 0x12, 0, 0, 0, 0]))

    def test_rejects_a_truncated_frame(self):
        with pytest.raises(DecodeError):
            decode_engine_rpm(bytes([2, 0x41]))


class TestVehicleSpeed:
    @pytest.mark.parametrize("raw,expected", [(0, 0), (1, 1), (100, 100), (255, 255)])
    def test_decodes_known_values(self, raw, expected):
        assert decode_vehicle_speed(obd_response(PID_VEHICLE_SPEED, raw)) == expected

    def test_value_is_already_km_per_hour(self):
        assert decode_vehicle_speed(obd_response(PID_VEHICLE_SPEED, 0x64)) == 100

    def test_rejects_a_response_for_a_different_pid(self):
        with pytest.raises(DecodeError, match="PID 0x0C"):
            decode_vehicle_speed(obd_response(PID_ENGINE_RPM, 0x0F, 0xA0))


class TestEcuBroadcast:
    def test_decodes_a_full_frame(self):
        frame = bytes([0xA0, 0x0F, 0x55, 0x00, 0x2A, 0x3C, 0x00, 0x00])
        assert decode_ecu_broadcast(frame) == EcuBroadcast(
            rpm=1000.0, coolant_raw=0x55, throttle_raw=0x2A, oil_pressure_raw=0x3C
        )

    def test_is_little_endian_unlike_the_obd_frames(self):
        # Same 1000 rpm as the OBD-II test above, but the byte order is
        # reversed. Getting these two the same way round is the single
        # easiest mistake to make in this file.
        assert decode_ecu_broadcast(bytes([0xA0, 0x0F, 0, 0, 0, 0])).rpm == 1000.0
        assert decode_ecu_broadcast(bytes([0x0F, 0xA0, 0, 0, 0, 0])).rpm == 10243.75

    def test_zeroed_frame_decodes_to_zeroes(self):
        assert decode_ecu_broadcast(bytes(8)) == EcuBroadcast(0.0, 0, 0, 0)

    def test_accepts_exactly_six_bytes(self):
        assert decode_ecu_broadcast(bytes([0, 0, 0, 0, 0, 0])).rpm == 0.0

    def test_rejects_a_short_frame(self):
        with pytest.raises(DecodeError, match="need 6"):
            decode_ecu_broadcast(bytes([0xA0, 0x0F, 0x55]))


class TestValidationIsActuallyEnforced:
    """Branches that no test reached, found by deleting them one at a time."""

    def test_a_length_byte_too_small_for_the_data_is_rejected(self):
        # Declares 1 data byte after mode and PID, then supplies 2.
        with pytest.raises(DecodeError, match="too small"):
            decode_engine_rpm(bytes([3, 0x41, 0x0C, 0x0F, 0xA0, 0, 0, 0]))

    def test_a_payload_shorter_than_the_pid_needs_is_rejected(self):
        # Length says 2 data bytes, the frame carries 1.
        with pytest.raises(DecodeError, match="truncated"):
            decode_engine_rpm(bytes([4, 0x41, 0x0C, 0x0F]))
