import asyncio

import pytest

from tion3s import protocol as p
from tion3s.client import TionClient, TionDisconnected, TionError, TionTimeout
from tion3s.protocol import AirIntake


def make_state_frame(speed=3, intake=2, temp=20, flags=0x0B) -> bytes:
    buf = bytearray(20)
    buf[0], buf[1], buf[19] = 0xB3, 0x10, 0x5A
    buf[2] = (intake << 4) | speed
    buf[3] = temp
    buf[4] = flags
    buf[6] = 18
    buf[7] = 22
    buf[9], buf[10] = 0x2C, 0x01
    buf[17], buf[18] = 0x04, 0xC7
    return bytes(buf)


class FakeChar:
    def __init__(self, uuid, properties):
        self.uuid = uuid
        self.properties = properties


class FakeService:
    def __init__(self, chars):
        self._chars = {c.uuid: c for c in chars}

    def get_characteristic(self, uuid):
        return self._chars.get(uuid)


class FakeServices:
    def __init__(self, service):
        self._service = service

    def get_service(self, uuid):
        return self._service if uuid == p.SERVICE_UUID else None


class FakeBleakClient:
    """Simulates the breather: answers commands with protocol-correct frames."""

    def __init__(self, write_props=("write-without-response", "write"), auto_respond=True):
        self.is_connected = False
        self.written: list[tuple[bytes, bool | None]] = []
        self.notify_cb = None
        self.auto_respond = auto_respond
        self.state_frame = make_state_frame()
        self.services = FakeServices(FakeService([
            FakeChar(p.WRITE_UUID, list(write_props)),
            FakeChar(p.NOTIFY_UUID, ["notify"]),
        ]))

    async def connect(self):
        self.is_connected = True

    async def disconnect(self):
        self.is_connected = False

    async def start_notify(self, uuid, callback):
        assert uuid == p.NOTIFY_UUID
        self.notify_cb = callback

    async def write_gatt_char(self, char, data, response=None):
        assert char.uuid == p.WRITE_UUID
        frame = bytes(data)
        self.written.append((frame, response))
        if self.auto_respond:
            self._respond(frame)

    def _respond(self, frame):
        kind = frame[1]
        if kind == p.CMD_SET_PARAMS:
            ack = bytearray(self.state_frame)
            ack[1] = p.RSP_SET_ACK
            ack[2] = frame[2]          # speed + intake nibbles pass through
            ack[3] = frame[3]          # target temp
            ack[4] = frame[5]          # flags layout differs between cmd and state
            self.emit(bytes(ack))
        elif kind == p.CMD_SET_TIME:
            ack = bytearray(self.state_frame)
            ack[1] = p.RSP_TIME_ACK
            self.emit(bytes(ack))
        elif kind == p.CMD_GET_PARAMS:
            self.emit(self.state_frame)
        elif kind == p.CMD_TIMER and frame[2] == 0:
            buf = bytearray(20)
            buf[0], buf[1], buf[19] = 0x3D, 0x40, 0x5A
            buf[2:10] = bytes([6, 30, 22, 0, 0, 0, 0, 0])
            self.emit(bytes(buf))

    def emit(self, frame):
        assert self.notify_cb is not None
        self.notify_cb(None, bytearray(frame))


async def make_client(fake=None, **kwargs):
    fake = fake or FakeBleakClient()
    client = TionClient("test-device", bleak_client=fake, **kwargs)
    await client.connect()
    return client, fake


async def test_connect_enables_notify_and_no_response_write():
    client, fake = await make_client()
    assert fake.notify_cb is not None
    await client.get_state()
    assert fake.written[0] == (p.get_params(), False)


async def test_get_state_parses_notification():
    client, fake = await make_client()
    state = await client.get_state()
    assert state.speed == 3 and state.intake == AirIntake.OUTDOOR
    assert state.firmware_hex == "C704"
    assert client.last_state == state


async def test_set_params_golden_frame_and_ack():
    client, fake = await make_client()
    state = await client.set_params(3, 20, AirIntake.OUTDOOR,
                                    power=True, heater=True, sound=True)
    sent, response = fake.written[0]
    assert sent == bytes.fromhex("3D020314020B01" + "00" * 12 + "5A")
    assert response is False
    assert state.speed == 3 and state.heater_temp == 20 and state.power


async def test_set_time_frame():
    client, fake = await make_client()
    state = await client.set_time(12, 34, 56)
    sent, _ = fake.written[0]
    assert sent == p.set_time(12, 34, 56)
    assert state.speed == 3


async def test_get_timers():
    client, fake = await make_client()
    slots = await client.get_timers()
    assert slots[0] == p.TimerSlot(6, 30) and slots[1] == p.TimerSlot(22, 0)


async def test_write_fallback_with_response():
    fake = FakeBleakClient(write_props=("write",))
    client, fake = await make_client(fake)
    await client.get_state()
    assert fake.written[0][1] is True


async def test_response_timeout():
    fake = FakeBleakClient(auto_respond=False)
    client, fake = await make_client(fake, response_timeout=0.05)
    with pytest.raises(TionTimeout):
        await client.get_state()


async def test_disconnect_fails_pending_wait():
    fake = FakeBleakClient(auto_respond=False)
    client, fake = await make_client(fake, response_timeout=5)
    task = asyncio.create_task(client.get_state())
    await asyncio.sleep(0.01)
    client._on_disconnect(fake)
    with pytest.raises(TionDisconnected):
        await task


async def test_write_after_disconnect_raises():
    client, fake = await make_client()
    await client.disconnect()
    with pytest.raises(TionDisconnected):
        await client.get_state()


async def test_malformed_notification_ignored():
    client, fake = await make_client()
    fake.emit(b"\x00" * 20)
    fake.emit(b"\xB3\x10\x5A")
    assert client.last_state is None
    state = await client.get_state()
    assert state.speed == 3


async def test_state_listener_called():
    client, fake = await make_client()
    seen = []
    client.on_state(seen.append)
    await client.get_state()
    assert len(seen) == 1 and seen[0].speed == 3


async def test_watch_polls_repeatedly():
    client, fake = await make_client()
    seen = []
    task = asyncio.create_task(client.watch(seen.append, interval=0.01))
    for _ in range(100):
        if len(seen) >= 3:
            break
        await asyncio.sleep(0.01)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert len(seen) >= 3
    assert all(f == p.get_params() for f, _ in fake.written)


async def test_missing_service_raises():
    fake = FakeBleakClient()
    fake.services = FakeServices(None)
    client = TionClient("test-device", bleak_client=fake)
    with pytest.raises(TionError):
        await client.connect()
