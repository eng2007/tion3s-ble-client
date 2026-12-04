import pytest

from tion3s import protocol as p
from tion3s.protocol import AirIntake, ProtocolError


def state_frame(**overrides) -> bytes:
    """Build a synthetic 0x10 state frame; kwargs are frame byte indices."""
    buf = bytearray(20)
    buf[0] = 0xB3
    buf[1] = 0x10
    buf[19] = 0x5A
    for idx, val in overrides.items():
        buf[int(idx)] = val & 0xFF
    return bytes(buf)


class TestGetParams:
    def test_golden(self):
        assert p.get_params() == bytes.fromhex("3D01" + "00" * 17 + "5A")

    def test_length_and_markers(self):
        f = p.get_params()
        assert len(f) == 20 and f[0] == 0x3D and f[19] == 0x5A


class TestSetParams:
    def test_golden_example_from_protocol_doc(self):
        # power on, speed 3, outdoor, heater 20C, sound on
        f = p.set_params(3, 20, AirIntake.OUTDOOR, power=True, heater=True, sound=True)
        assert f == bytes.fromhex("3D020314020B01" + "00" * 12 + "5A")

    def test_flags(self):
        f = p.set_params(1, 0, AirIntake.ROOM, power=False, heater=False, sound=False)
        assert f[5] == 0x00
        f = p.set_params(1, 0, AirIntake.ROOM, power=True, heater=False, sound=False)
        assert f[5] == 0x02
        f = p.set_params(1, 0, AirIntake.ROOM, power=False, heater=True, sound=False)
        assert f[5] == 0x01
        f = p.set_params(1, 0, AirIntake.ROOM, power=False, heater=False, sound=True)
        assert f[5] == 0x08

    def test_intake_values(self):
        for intake, raw in [(AirIntake.ROOM, 0), (AirIntake.MIXED, 1), (AirIntake.OUTDOOR, 2)]:
            f = p.set_params(2, 10, intake, power=True, heater=False, sound=False)
            assert f[4] == raw

    def test_constant_byte6(self):
        f = p.set_params(6, 30, AirIntake.MIXED, power=True, heater=True, sound=True)
        assert f[6] == 0x01

    def test_reset_filters_bit(self):
        f = p.set_params(3, 15, AirIntake.OUTDOOR, power=True, heater=False,
                         sound=True, reset_filters=True)
        assert f[7] == 0x02
        f = p.set_params(3, 15, AirIntake.OUTDOOR, power=True, heater=False, sound=True)
        assert f[7] == 0x00

    def test_skip_settings_byte10(self):
        f = p.set_params(3, 15, AirIntake.OUTDOOR, power=True, heater=False,
                         sound=True, skip_settings=True)
        assert f[10] == 0x01

    def test_speed_range(self):
        for bad in (0, 7, -1):
            with pytest.raises(ProtocolError):
                p.set_params(bad, 10, AirIntake.ROOM, power=True, heater=False, sound=False)

    def test_temp_range(self):
        for bad in (-1, 31):
            with pytest.raises(ProtocolError):
                p.set_params(3, bad, AirIntake.ROOM, power=True, heater=False, sound=False)


class TestSetTime:
    def test_golden_offset_quirk(self):
        f = p.set_time(12, 34, 56)
        assert f[1] == 0x03
        assert f[2:5] == b"\x00\x00\x00"  # original quirk: payload starts at [5]
        assert f[5] == 12 and f[6] == 34 and f[7] == 56
        assert f[19] == 0x5A

    def test_invalid(self):
        with pytest.raises(ProtocolError):
            p.set_time(24, 0, 0)
        with pytest.raises(ProtocolError):
            p.set_time(0, 60, 0)


class TestTimers:
    def test_request_golden(self):
        f = p.timer_request()
        assert f[1] == 0x04 and f[2] == 0x00

    def test_set_bitfields(self):
        f = p.timer_set(2, timer_on=True, switch_on=False, speed=4,
                        intake=AirIntake.MIXED, heater=True, temp=21,
                        hours=7, minutes=30)
        assert f[2] == 0x01
        assert f[3] == 0x40 | 0x10 | 2          # bit6 set, timer_on, id
        assert f[4] == (1 << 4) | 4             # intake<<4 | speed
        assert f[5] == (1 << 6) | 21            # heater<<6 | temp
        assert f[6] == 7 and f[7] == 30

    def test_set_switch_on(self):
        f = p.timer_set(0, timer_on=False, switch_on=True, speed=1,
                        intake=AirIntake.ROOM, heater=False, temp=0,
                        hours=0, minutes=0)
        assert f[3] == 0x40 | 0x20

    def test_invalid_id(self):
        with pytest.raises(ProtocolError):
            p.timer_set(4, timer_on=True, switch_on=True, speed=1,
                        intake=AirIntake.ROOM, heater=False, temp=0,
                        hours=0, minutes=0)

    def test_parse_response(self):
        buf = bytearray(20)
        buf[0], buf[1], buf[19] = 0x3D, 0x40, 0x5A
        buf[2:10] = bytes([6, 30, 22, 0, 8, 15, 0, 0])
        slots = p.parse_timers(bytes(buf))
        assert slots == [p.TimerSlot(6, 30), p.TimerSlot(22, 0),
                         p.TimerSlot(8, 15), p.TimerSlot(0, 0)]


class TestParseState:
    def test_full_state(self):
        f = state_frame(**{
            "2": 0x23,        # intake outdoor (2), speed 3
            "3": 20,          # heater target
            "4": 0x2B,        # heater|power|sound|magicair
            "5": 0x01,        # presets on
            "6": 18, "7": 22, # output sensors -> 20
            "8": 0xFB,        # input -5
            "9": 0x2C, "10": 0x01,  # 300 days LE
            "11": 14, "12": 45,
            "13": 3,          # EC03
            "17": 0x04, "18": 0xC7,
        })
        s = p.parse_state(f)
        assert s.power and s.speed == 3
        assert s.intake == AirIntake.OUTDOOR
        assert s.heater_on and s.heater_temp == 20
        assert s.input_temp == -5
        assert s.output_temp == 20
        assert s.sound and s.magicair_connected and s.presets_on
        assert not s.timer_active
        assert s.filter_days == 300
        assert s.filter_percent == 83
        assert (s.hours, s.minutes) == (14, 45)
        assert s.error == "EC03"
        assert s.firmware_version == 0x04C7
        assert s.firmware_hex == "C704"

    def test_speed_zero_forces_power_off(self):
        f = state_frame(**{"2": 0x20, "4": 0x02})
        s = p.parse_state(f)
        assert s.speed == 0 and not s.power

    def test_set_ack_parsed_as_state(self):
        buf = bytearray(state_frame(**{"2": 0x01}))
        buf[1] = 0x20
        s = p.parse_state(bytes(buf))
        assert s.speed == 1

    def test_intake_mapping(self):
        for raw, expected in [(0, AirIntake.ROOM), (1, AirIntake.MIXED),
                              (2, AirIntake.OUTDOOR), (3, AirIntake.OUTDOOR)]:
            s = p.parse_state(state_frame(**{"2": raw << 4}))
            assert s.intake == expected

    def test_negative_heater_temp(self):
        s = p.parse_state(state_frame(**{"3": 0xFF}))
        assert s.heater_temp == -1

    def test_output_temp_fallbacks(self):
        assert p.parse_state(state_frame(**{"6": 0, "7": 10})).output_temp == 10
        assert p.parse_state(state_frame(**{"6": 10, "7": 0})).output_temp == 10
        assert p.parse_state(state_frame(**{"6": 0, "7": 0})).output_temp == 0
        # Java-style truncation toward zero for negative average
        assert p.parse_state(state_frame(**{"6": 0xFD, "7": 0xFE})).output_temp == -2

    def test_filter_days_clamped(self):
        for raw in (0, 361, 65535):
            s = p.parse_state(state_frame(**{"9": raw & 0xFF, "10": raw >> 8}))
            assert s.filter_days == 1

    def test_error_codes_all(self):
        for code in range(1, 16):
            s = p.parse_state(state_frame(**{"13": code}))
            assert s.error == f"EC{code:02d}"
        assert p.parse_state(state_frame(**{"13": 0})).error is None
        assert p.parse_state(state_frame(**{"13": 16})).error is None

    def test_timer_active_flag(self):
        assert p.parse_state(state_frame(**{"4": 0x04})).timer_active

    def test_bad_frames(self):
        with pytest.raises(ProtocolError):
            p.parse_state(b"\x3D\x10" + b"\x00" * 16)  # short
        bad = bytearray(state_frame())
        bad[0] = 0
        with pytest.raises(ProtocolError):
            p.parse_state(bytes(bad))
        bad = bytearray(state_frame())
        bad[1] = 0x40
        with pytest.raises(ProtocolError):
            p.parse_state(bytes(bad))


class TestResponseKind:
    def test_kinds(self):
        for kind in (0x10, 0x20, 0x30, 0x40):
            buf = bytearray(20)
            buf[0], buf[1], buf[19] = 0xB3, kind, 0x5A
            assert p.response_kind(bytes(buf)) == kind
