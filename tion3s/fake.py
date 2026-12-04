"""Virtual Tion 3S breather for demo mode and UI testing.

Implements the same async surface as TionClient so the web layer
treats real and demo devices uniformly.
"""

from __future__ import annotations

from datetime import datetime

from tion3s.protocol import AirIntake, DeviceState, TimerSlot

DEMO_ADDRESS = "demo-device"
DEMO_NAME = "Tion Breezer 3S (демо)"


class FakeBreather:
    def __init__(self, address: str = DEMO_ADDRESS):
        self.address = address
        self.last_state: DeviceState | None = None
        self._connected = False
        self._speed = 3
        self._temp = 20
        self._intake = AirIntake.OUTDOOR
        self._power = True
        self._heater = False
        self._sound = True
        self._filter_days = 300
        self._time_offset = 0  # seconds added to wall clock by set_time

    async def connect(self) -> None:
        self._connected = True

    async def disconnect(self) -> None:
        self._connected = False

    async def get_state(self) -> DeviceState:
        return self._build_state()

    async def set_params(
        self,
        speed: int,
        temp: int,
        intake: AirIntake,
        *,
        power: bool,
        heater: bool,
        sound: bool,
        reset_filters: bool = False,
        skip_settings: bool = False,
    ) -> DeviceState:
        if not skip_settings:
            self._speed, self._temp, self._intake = speed, temp, intake
            self._power, self._heater, self._sound = power, heater, sound
        if reset_filters:
            self._filter_days = 360
        return self._build_state()

    async def set_time(self, hours: int, minutes: int, seconds: int) -> DeviceState:
        now = datetime.now()
        target = now.replace(hour=hours, minute=minutes, second=seconds, microsecond=0)
        self._time_offset = int((target - now).total_seconds())
        return self._build_state()

    async def get_timers(self) -> list[TimerSlot]:
        return [TimerSlot(6, 30), TimerSlot(22, 0), TimerSlot(0, 0), TimerSlot(0, 0)]

    def _build_state(self) -> DeviceState:
        now = datetime.now().timestamp() + self._time_offset
        device_time = datetime.fromtimestamp(now)
        input_temp = -5
        output_temp = self._temp if (self._heater and self._power) else input_temp + 2
        speed = self._speed if self._power else 0
        state = DeviceState(
            power=self._power,
            speed=speed,
            intake=self._intake,
            heater_on=self._heater,
            heater_temp=self._temp,
            input_temp=input_temp,
            output_temp=output_temp,
            sound=self._sound,
            timer_active=False,
            magicair_connected=False,
            presets_on=False,
            filter_days=self._filter_days,
            filter_percent=self._filter_days * 100 // 360,
            hours=device_time.hour,
            minutes=device_time.minute,
            error=None,
            firmware_version=0x04C7,
            firmware_hex="C704",
        )
        self.last_state = state
        return state
