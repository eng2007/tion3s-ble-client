"""Tion 3S BLE frame definitions and parsers."""

from __future__ import annotations

from dataclasses import dataclass
from enum import IntEnum

FRAME_LEN = 20
FRAME_START = 0x3D      # '=' — requests (app → device)
FRAME_RSP_START = 0xB3  # responses (device → app)
FRAME_END = 0x5A        # 'Z'
PAYLOAD_LEN = 17

SERVICE_UUID = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
WRITE_UUID = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
NOTIFY_UUID = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
CCCD_UUID = "00002902-0000-1000-8000-00805f9b34fb"

DEVICE_NAME = "Tion Breezer 3S"

CMD_GET_PARAMS = 0x01
CMD_SET_PARAMS = 0x02
CMD_SET_TIME = 0x03
CMD_TIMER = 0x04
CMD_PAIRING = 0x05

RSP_STATE = 0x10
RSP_SET_ACK = 0x20
RSP_TIME_ACK = 0x30
RSP_TIMER = 0x40

ERROR_CODES = tuple(f"EC{i:02d}" for i in range(1, 16))

FILTER_DAYS_MAX = 360


class AirIntake(IntEnum):
    ROOM = 0     # recirculation, damper closed
    MIXED = 1    # 50/50 room/outdoor
    OUTDOOR = 2  # fresh air from street


class ProtocolError(ValueError):
    pass


def _s8(value: int) -> int:
    return value - 256 if value > 127 else value


def _check_frame(frame: bytes) -> None:
    if len(frame) != FRAME_LEN:
        raise ProtocolError(f"frame length {len(frame)} != {FRAME_LEN}")
    if frame[0] not in (FRAME_START, FRAME_RSP_START) or frame[19] != FRAME_END:
        raise ProtocolError("bad frame markers")


def _frame(cmd: int, payload: bytes = b"") -> bytes:
    if len(payload) > PAYLOAD_LEN:
        raise ProtocolError("payload too long")
    buf = bytearray(FRAME_LEN)
    buf[0] = FRAME_START
    buf[1] = cmd
    buf[2:2 + len(payload)] = payload
    buf[19] = FRAME_END
    return bytes(buf)


def get_params() -> bytes:
    return _frame(CMD_GET_PARAMS)


def set_params(
    speed: int,
    temp: int,
    intake: AirIntake,
    *,
    power: bool,
    heater: bool,
    sound: bool,
    reset_filters: bool = False,
    skip_settings: bool = False,
) -> bytes:
    if not 1 <= speed <= 6:
        raise ProtocolError(f"speed {speed} out of range 1..6")
    if not 0 <= temp <= 30:
        raise ProtocolError(f"temp {temp} out of range 0..30")
    flags = int(heater) | (int(power) << 1) | (int(sound) << 3)
    payload = bytearray(PAYLOAD_LEN)
    payload[0] = speed
    payload[1] = temp & 0xFF
    payload[2] = int(intake)
    payload[3] = flags
    payload[4] = 0x01  # constant in every original SetParams frame
    if reset_filters:
        payload[5] |= 0x02
    if skip_settings:
        payload[8] = 0x01
    return _frame(CMD_SET_PARAMS, bytes(payload))


def set_time(hours: int, minutes: int, seconds: int) -> bytes:
    if not (0 <= hours <= 23 and 0 <= minutes <= 59 and 0 <= seconds <= 59):
        raise ProtocolError("invalid time")
    payload = bytearray(PAYLOAD_LEN)
    # Original app writes time at frame[5..7] (offset quirk), frame[2..4] stay zero.
    payload[3] = hours
    payload[4] = minutes
    payload[5] = seconds
    return _frame(CMD_SET_TIME, bytes(payload))


def timer_request() -> bytes:
    return _frame(CMD_TIMER, b"\x00")


def timer_set(
    timer_id: int,
    *,
    timer_on: bool,
    switch_on: bool,
    speed: int,
    intake: AirIntake,
    heater: bool,
    temp: int,
    hours: int,
    minutes: int,
) -> bytes:
    if not 0 <= timer_id <= 3:
        raise ProtocolError(f"timer_id {timer_id} out of range 0..3")
    if not 1 <= speed <= 6:
        raise ProtocolError(f"speed {speed} out of range 1..6")
    if not 0 <= temp <= 30:
        raise ProtocolError(f"temp {temp} out of range 0..30")
    if not (0 <= hours <= 23 and 0 <= minutes <= 59):
        raise ProtocolError("invalid timer start time")
    b3 = 0x40 | (int(switch_on) << 5) | (int(timer_on) << 4) | timer_id
    b4 = (int(intake) << 4) | speed
    b5 = (int(heater) << 6) | temp
    return _frame(CMD_TIMER, bytes([0x01, b3, b4, b5, hours, minutes]))


def response_kind(frame: bytes) -> int:
    _check_frame(frame)
    return frame[1]


@dataclass(frozen=True)
class DeviceState:
    power: bool
    speed: int
    intake: AirIntake
    heater_on: bool
    heater_temp: int
    input_temp: int
    output_temp: int
    sound: bool
    timer_active: bool
    magicair_connected: bool
    presets_on: bool
    filter_days: int
    filter_percent: int
    hours: int
    minutes: int
    error: str | None
    firmware_version: int
    firmware_hex: str


def _output_temp(sensor_a: int, sensor_b: int) -> int:
    # Mirrors the original averaging with invalid-value fallbacks;
    # division truncates toward zero like Java int division.
    first = sensor_a if sensor_a > 0 else sensor_b
    second = sensor_b if sensor_b > 0 else sensor_a
    return int((first + second) / 2)


def parse_state(frame: bytes) -> DeviceState:
    _check_frame(frame)
    kind = frame[1]
    if kind not in (RSP_STATE, RSP_SET_ACK, RSP_TIME_ACK):
        raise ProtocolError(f"not a state frame: 0x{kind:02X}")

    speed = frame[2] & 0x0F
    intake_raw = (frame[2] >> 4) & 0x0F
    intake = AirIntake.MIXED if intake_raw == 1 else (
        AirIntake.ROOM if intake_raw == 0 else AirIntake.OUTDOOR
    )
    flags = frame[4]
    days_raw = frame[9] | (frame[10] << 8)
    days = days_raw if 0 < days_raw <= FILTER_DAYS_MAX else 1
    error_code = frame[13]
    error = ERROR_CODES[error_code - 1] if 1 <= error_code <= len(ERROR_CODES) else None

    return DeviceState(
        power=bool(flags & 0x02) and speed != 0,
        speed=speed,
        intake=intake,
        heater_on=bool(flags & 0x01),
        heater_temp=_s8(frame[3]),
        input_temp=_s8(frame[8]),
        output_temp=_output_temp(_s8(frame[6]), _s8(frame[7])),
        sound=bool(flags & 0x08),
        timer_active=bool(flags & 0x04),
        magicair_connected=bool(flags & 0x20),
        presets_on=bool(frame[5] & 0x01),
        filter_days=days,
        filter_percent=days * 100 // FILTER_DAYS_MAX,
        hours=frame[11],
        minutes=frame[12],
        error=error,
        firmware_version=(frame[17] << 8) | frame[18],
        firmware_hex=f"{frame[18]:02X}{frame[17]:02X}",
    )


@dataclass(frozen=True)
class TimerSlot:
    hours: int
    minutes: int


def parse_timers(frame: bytes) -> list[TimerSlot]:
    _check_frame(frame)
    if frame[1] != RSP_TIMER:
        raise ProtocolError(f"not a timer frame: 0x{frame[1]:02X}")
    return [TimerSlot(frame[2 + i * 2], frame[3 + i * 2]) for i in range(4)]
