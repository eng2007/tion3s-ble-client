"""BLE transport for Tion 3S on top of bleak."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import Awaitable, Callable

from bleak import BleakClient, BleakScanner
from bleak.backends.characteristic import BleakGATTCharacteristic

from tion3s import protocol as p
from tion3s.protocol import AirIntake, DeviceState, ProtocolError, TimerSlot

log = logging.getLogger(__name__)

StateCallback = Callable[[DeviceState], Awaitable[None] | None]


class TionError(Exception):
    pass


class TionTimeout(TionError):
    pass


class TionDisconnected(TionError):
    pass


@dataclass(frozen=True)
class FoundDevice:
    address: str
    name: str
    rssi: int | None
    discoverable: bool | None  # None = flags unavailable on this platform


def _advertisement_flags(adv) -> int | None:
    try:
        _, raw = adv.platform_data
        for event in (raw.adv, raw.scan):
            if event is not None and event.advertisement.flags is not None:
                return int(event.advertisement.flags)
        return None
    except Exception:
        return None


async def scan(timeout: float = 5.0, *, pairing_only: bool = False) -> list[FoundDevice]:
    found: dict[str, FoundDevice] = {}
    devices = await BleakScanner.discover(timeout=timeout, return_adv=True)
    for dev, adv in devices.values():
        name = dev.name or adv.local_name or ""
        if "tion" not in name.lower():
            continue
        flags = _advertisement_flags(adv)
        discoverable = None if flags is None else bool(flags & 0x03)
        if pairing_only and discoverable is not True:
            continue
        found[dev.address] = FoundDevice(dev.address, name, adv.rssi, discoverable)
    return sorted(found.values(), key=lambda d: d.rssi or -999, reverse=True)


class TionClient:
    """One connection to one breather. Inject `bleak_client` for tests."""

    def __init__(
        self,
        address: str,
        *,
        bleak_client: BleakClient | None = None,
        response_timeout: float = 5.0,
    ):
        self.address = address
        self.response_timeout = response_timeout
        self.last_state: DeviceState | None = None
        self._bleak = bleak_client or BleakClient(
            address, disconnected_callback=self._on_disconnect
        )
        self._write_char: BleakGATTCharacteristic | None = None
        self._write_response: bool | None = None
        self._state_future: asyncio.Future[DeviceState] | None = None
        self._timer_future: asyncio.Future[list[TimerSlot]] | None = None
        self._state_listeners: list[StateCallback] = []
        self._disconnected = False

    def _on_disconnect(self, _client) -> None:
        self._disconnected = True
        for fut in (self._state_future, self._timer_future):
            if fut is not None and not fut.done():
                fut.set_exception(TionDisconnected(f"device {self.address} disconnected"))

    def on_state(self, callback: StateCallback) -> None:
        self._state_listeners.append(callback)

    async def connect(self) -> None:
        await self._bleak.connect()
        service = self._bleak.services.get_service(p.SERVICE_UUID)
        if service is None:
            raise TionError(f"NUS service {p.SERVICE_UUID} not found on {self.address}")
        self._write_char = service.get_characteristic(p.WRITE_UUID)
        if self._write_char is None:
            raise TionError("write characteristic not found")
        self._write_response = "write-without-response" not in self._write_char.properties
        if self._write_response:
            log.warning("write-without-response unavailable, falling back to write with response")
        await self._bleak.start_notify(p.NOTIFY_UUID, self._on_notify)

    async def disconnect(self) -> None:
        if self._bleak.is_connected:
            await self._bleak.disconnect()

    async def __aenter__(self) -> "TionClient":
        await self.connect()
        return self

    async def __aexit__(self, *exc) -> None:
        await self.disconnect()

    def _on_notify(self, _char: BleakGATTCharacteristic, data: bytearray) -> None:
        frame = bytes(data)
        try:
            kind = p.response_kind(frame)
        except ProtocolError:
            log.warning("malformed notification (%d bytes), ignored", len(frame))
            return
        if kind in (p.RSP_STATE, p.RSP_SET_ACK, p.RSP_TIME_ACK):
            state = p.parse_state(frame)
            self.last_state = state
            if self._state_future is not None and not self._state_future.done():
                self._state_future.set_result(state)
            for cb in self._state_listeners:
                try:
                    result = cb(state)
                    if asyncio.iscoroutine(result):
                        asyncio.ensure_future(result)
                except Exception:
                    log.exception("state listener failed")
        elif kind == p.RSP_TIMER:
            if self._timer_future is not None and not self._timer_future.done():
                self._timer_future.set_result(p.parse_timers(frame))
        else:
            log.debug("unhandled response kind 0x%02X", kind)

    async def _write(self, frame: bytes) -> None:
        if self._disconnected or not self._bleak.is_connected:
            raise TionDisconnected(f"device {self.address} is not connected")
        if self._write_char is None:
            raise TionError("not connected")
        await self._bleak.write_gatt_char(
            self._write_char, frame, response=self._write_response
        )

    async def _request_state(self, frame: bytes) -> DeviceState:
        # Future must exist before the write: the device can answer while
        # write_gatt_char is still awaiting completion.
        self._state_future = asyncio.get_running_loop().create_future()
        try:
            await self._write(frame)
            return await asyncio.wait_for(self._state_future, self.response_timeout)
        except asyncio.TimeoutError:
            raise TionTimeout(f"no state response within {self.response_timeout}s") from None
        finally:
            self._state_future = None

    async def get_state(self) -> DeviceState:
        return await self._request_state(p.get_params())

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
        frame = p.set_params(
            speed, temp, intake, power=power, heater=heater, sound=sound,
            reset_filters=reset_filters, skip_settings=skip_settings,
        )
        return await self._request_state(frame)

    async def set_time(self, hours: int, minutes: int, seconds: int) -> DeviceState:
        return await self._request_state(p.set_time(hours, minutes, seconds))

    async def get_timers(self) -> list[TimerSlot]:
        self._timer_future = asyncio.get_running_loop().create_future()
        try:
            await self._write(p.timer_request())
            return await asyncio.wait_for(self._timer_future, self.response_timeout)
        except asyncio.TimeoutError:
            raise TionTimeout(f"no timer response within {self.response_timeout}s") from None
        finally:
            self._timer_future = None

    async def watch(self, callback: StateCallback, interval: float = 5.0) -> None:
        while not self._disconnected:
            state = await self.get_state()
            result = callback(state)
            if asyncio.iscoroutine(result):
                await result
            await asyncio.sleep(interval)
