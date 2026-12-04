"""Local web UI backend for the Tion 3S client (aiohttp, loopback only)."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path

from aiohttp import web
from bleak.exc import BleakError

from tion3s import protocol as p
from tion3s.client import TionClient, TionError, scan
from tion3s.fake import DEMO_ADDRESS, DEMO_NAME, FakeBreather
from tion3s.protocol import AirIntake, DeviceState

log = logging.getLogger(__name__)

STATIC_DIR = Path(__file__).parent / "static"
POLL_INTERVAL = 5.0
INTAKE_NAMES = {AirIntake.ROOM: "room", AirIntake.MIXED: "mixed", AirIntake.OUTDOOR: "outdoor"}
INTAKE_BY_NAME = {v: k for k, v in INTAKE_NAMES.items()}


def state_to_dict(state: DeviceState) -> dict:
    data = asdict(state)
    data["intake"] = INTAKE_NAMES[state.intake]
    return data


@dataclass
class ManagedDevice:
    address: str
    name: str
    demo: bool
    client: object
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    state: DeviceState | None = None
    error: str | None = None
    poll_task: asyncio.Task | None = None
    last_speed: int = 3

    def remember(self, state: DeviceState) -> None:
        self.state = state
        if state.speed > 0:
            self.last_speed = state.speed

    def snapshot(self) -> dict:
        return {
            "address": self.address,
            "name": self.name,
            "demo": self.demo,
            "error": self.error,
            "state": state_to_dict(self.state) if self.state else None,
        }


class DeviceManager:
    def __init__(self, demo: bool = False):
        self.demo = demo
        self._devices: dict[str, ManagedDevice] = {}

    def get(self, address: str) -> ManagedDevice:
        dev = self._devices.get(address)
        if dev is None:
            raise KeyError(address)
        return dev

    def snapshots(self) -> list[dict]:
        return [d.snapshot() for d in self._devices.values()]

    async def add(self, address: str, name: str | None = None, *, demo: bool = False) -> ManagedDevice:
        if address in self._devices:
            return self._devices[address]
        client = FakeBreather(address) if demo else TionClient(address)
        dev = ManagedDevice(address=address, name=name or (DEMO_NAME if demo else p.DEVICE_NAME),
                            demo=demo, client=client)
        await client.connect()
        dev.remember(await client.get_state())
        self._devices[address] = dev
        dev.poll_task = asyncio.create_task(self._poll(dev))
        return dev

    async def remove(self, address: str) -> None:
        dev = self._devices.pop(address, None)
        if dev is None:
            return
        if dev.poll_task:
            dev.poll_task.cancel()
            try:
                await dev.poll_task
            except asyncio.CancelledError:
                pass
        await dev.client.disconnect()

    async def close(self) -> None:
        for address in list(self._devices):
            await self.remove(address)

    async def _poll(self, dev: ManagedDevice) -> None:
        while True:
            await asyncio.sleep(POLL_INTERVAL)
            if dev.lock.locked():
                continue
            async with dev.lock:
                try:
                    dev.remember(await dev.client.get_state())
                    dev.error = None
                except (TionError, BleakError) as exc:
                    dev.error = str(exc)

    async def command(self, address: str, coro_factory) -> DeviceState:
        dev = self.get(address)
        async with dev.lock:
            state = await coro_factory(dev.client)
            dev.remember(state)
            dev.error = None
            return state

    async def scan(self, timeout: float) -> list[dict]:
        if self.demo:
            return [{"address": DEMO_ADDRESS, "name": DEMO_NAME, "rssi": -50, "discoverable": True}]
        found = await scan(timeout=timeout)
        return [asdict(d) for d in found]


MANAGER_KEY = web.AppKey("manager", DeviceManager)


def _json_error(status: int, message: str) -> web.Response:
    return web.json_response({"error": message}, status=status)


async def h_index(request: web.Request) -> web.Response:
    return web.FileResponse(STATIC_DIR / "index.html")


async def h_scan(request: web.Request) -> web.Response:
    manager: DeviceManager = request.app[MANAGER_KEY]
    try:
        timeout = float(request.query.get("timeout", "5"))
    except ValueError:
        return _json_error(400, "неверный timeout")
    try:
        devices = await manager.scan(timeout)
    except BleakError as exc:
        return _json_error(503, f"Bluetooth недоступен: {exc}")
    return web.json_response({"devices": devices})


async def h_devices(request: web.Request) -> web.Response:
    return web.json_response({"devices": request.app[MANAGER_KEY].snapshots()})


async def _body(request: web.Request) -> dict:
    try:
        data = await request.json()
    except Exception:
        raise web.HTTPBadRequest(text="ожидается JSON")
    if not isinstance(data, dict):
        raise web.HTTPBadRequest(text="ожидается JSON-объект")
    return data


async def h_connect(request: web.Request) -> web.Response:
    manager: DeviceManager = request.app[MANAGER_KEY]
    data = await _body(request)
    address = data.get("address")
    if not address:
        return _json_error(400, "нужен address")
    try:
        dev = await manager.add(address, data.get("name"))
    except (TionError, BleakError, OSError) as exc:
        return _json_error(502, f"не удалось подключиться: {exc}")
    return web.json_response(dev.snapshot())


async def h_demo(request: web.Request) -> web.Response:
    manager: DeviceManager = request.app[MANAGER_KEY]
    dev = await manager.add(DEMO_ADDRESS, DEMO_NAME, demo=True)
    return web.json_response(dev.snapshot())


async def h_disconnect(request: web.Request) -> web.Response:
    data = await _body(request)
    await request.app[MANAGER_KEY].remove(data.get("address", ""))
    return web.json_response({"ok": True})


def _validate_set(data: dict, current: DeviceState | None, fallback_speed: int = 3) -> dict:
    params = {
        "speed": current.speed if current and current.speed else fallback_speed,
        "temp": current.heater_temp if current else 20,
        "intake": current.intake if current else AirIntake.OUTDOOR,
        "power": current.power if current else True,
        "heater": current.heater_on if current else False,
        "sound": current.sound if current else True,
    }
    if "speed" in data:
        if not isinstance(data["speed"], int) or not 1 <= data["speed"] <= 6:
            raise ValueError("speed должен быть 1..6")
        params["speed"] = data["speed"]
    if "temp" in data:
        if not isinstance(data["temp"], int) or not 0 <= data["temp"] <= 30:
            raise ValueError("temp должен быть 0..30")
        params["temp"] = data["temp"]
    if "intake" in data:
        if data["intake"] not in INTAKE_BY_NAME:
            raise ValueError("intake должен быть room/mixed/outdoor")
        params["intake"] = INTAKE_BY_NAME[data["intake"]]
    for key in ("power", "heater", "sound", "reset_filters"):
        if key in data:
            if not isinstance(data[key], bool):
                raise ValueError(f"{key} должен быть true/false")
            params[key] = data[key]
    return params


async def h_set(request: web.Request) -> web.Response:
    manager: DeviceManager = request.app[MANAGER_KEY]
    data = await _body(request)
    address = data.get("address", "")
    try:
        dev = manager.get(address)
    except KeyError:
        return _json_error(404, "устройство не подключено")
    try:
        params = _validate_set(data, dev.state, dev.last_speed)
    except ValueError as exc:
        return _json_error(400, str(exc))
    try:
        state = await manager.command(address, lambda c: c.set_params(**params))
    except (TionError, BleakError, p.ProtocolError) as exc:
        return _json_error(502, str(exc))
    return web.json_response(state_to_dict(state))


async def h_time(request: web.Request) -> web.Response:
    manager: DeviceManager = request.app[MANAGER_KEY]
    data = await _body(request)
    address = data.get("address", "")
    try:
        manager.get(address)
    except KeyError:
        return _json_error(404, "устройство не подключено")
    now = datetime.now()
    try:
        state = await manager.command(
            address, lambda c: c.set_time(now.hour, now.minute, now.second)
        )
    except (TionError, BleakError) as exc:
        return _json_error(502, str(exc))
    return web.json_response(state_to_dict(state))


async def _on_cleanup(app: web.Application) -> None:
    await app[MANAGER_KEY].close()


def create_app(demo: bool = False, manager: DeviceManager | None = None) -> web.Application:
    app = web.Application()
    app[MANAGER_KEY] = manager or DeviceManager(demo=demo)
    app.router.add_get("/", h_index)
    app.router.add_get("/api/scan", h_scan)
    app.router.add_get("/api/devices", h_devices)
    app.router.add_post("/api/connect", h_connect)
    app.router.add_post("/api/demo", h_demo)
    app.router.add_post("/api/disconnect", h_disconnect)
    app.router.add_post("/api/set", h_set)
    app.router.add_post("/api/time", h_time)
    app.router.add_static("/", STATIC_DIR)
    app.on_cleanup.append(_on_cleanup)
    return app


def run(host: str = "127.0.0.1", port: int = 8321, demo: bool = False) -> None:
    web.run_app(create_app(demo=demo), host=host, port=port, print=lambda msg: log.info(msg))