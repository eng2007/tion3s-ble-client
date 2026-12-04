import pytest

from tion3s.fake import DEMO_ADDRESS
from tion3s.web import create_app


@pytest.fixture
async def api(aiohttp_client):
    return await aiohttp_client(create_app(demo=True))


async def test_demo_add_and_state(api):
    r = await api.post("/api/demo")
    assert r.status == 200
    dev = await r.json()
    assert dev["address"] == DEMO_ADDRESS and dev["demo"] is True
    assert dev["state"]["speed"] == 3

    r = await api.get("/api/devices")
    devices = (await r.json())["devices"]
    assert len(devices) == 1 and devices[0]["state"]["intake"] == "outdoor"


async def test_set_speed_intake_heater_power(api):
    await api.post("/api/demo")
    r = await api.post("/api/set", json={"address": DEMO_ADDRESS, "speed": 5})
    assert r.status == 200
    assert (await r.json())["speed"] == 5

    r = await api.post("/api/set", json={"address": DEMO_ADDRESS, "intake": "mixed"})
    assert (await r.json())["intake"] == "mixed"

    r = await api.post("/api/set", json={"address": DEMO_ADDRESS, "heater": True, "temp": 25})
    body = await r.json()
    assert body["heater_on"] is True and body["heater_temp"] == 25
    assert body["output_temp"] == 25  # demo simulates heating

    r = await api.post("/api/set", json={"address": DEMO_ADDRESS, "power": False})
    body = await r.json()
    assert body["power"] is False and body["speed"] == 0


async def test_set_keeps_unspecified_fields(api):
    await api.post("/api/demo")
    await api.post("/api/set", json={"address": DEMO_ADDRESS, "speed": 6, "temp": 28})
    r = await api.post("/api/set", json={"address": DEMO_ADDRESS, "sound": False})
    body = await r.json()
    assert body["speed"] == 6 and body["heater_temp"] == 28 and body["sound"] is False


async def test_reset_filters(api):
    await api.post("/api/demo")
    r = await api.post("/api/set", json={"address": DEMO_ADDRESS, "reset_filters": True})
    assert (await r.json())["filter_days"] == 360


async def test_set_validation(api):
    await api.post("/api/demo")
    for payload, code in [
        ({"speed": 7}, 400),
        ({"speed": "3"}, 400),
        ({"temp": 31}, 400),
        ({"intake": "street"}, 400),
        ({"power": "on"}, 400),
    ]:
        r = await api.post("/api/set", json={"address": DEMO_ADDRESS, **payload})
        assert r.status == code, payload


async def test_unknown_device_404(api):
    r = await api.post("/api/set", json={"address": "FF:FF", "speed": 3})
    assert r.status == 404
    r = await api.post("/api/time", json={"address": "FF:FF"})
    assert r.status == 404


async def test_time(api):
    await api.post("/api/demo")
    r = await api.post("/api/time", json={"address": DEMO_ADDRESS})
    assert r.status == 200
    body = await r.json()
    assert 0 <= body["hours"] <= 23 and 0 <= body["minutes"] <= 59


async def test_disconnect(api):
    await api.post("/api/demo")
    r = await api.post("/api/disconnect", json={"address": DEMO_ADDRESS})
    assert r.status == 200
    devices = (await (await api.get("/api/devices")).json())["devices"]
    assert devices == []


async def test_scan_demo(api):
    r = await api.get("/api/scan")
    assert r.status == 200
    devices = (await r.json())["devices"]
    assert devices[0]["address"] == DEMO_ADDRESS


async def test_scan_bad_timeout(api):
    r = await api.get("/api/scan?timeout=abc")
    assert r.status == 400


async def test_connect_requires_address(api):
    r = await api.post("/api/connect", json={})
    assert r.status == 400


async def test_bad_json(api):
    r = await api.post("/api/set", data="not json", headers={"Content-Type": "application/json"})
    assert r.status == 400


async def test_double_demo_add_idempotent(api):
    await api.post("/api/demo")
    await api.post("/api/demo")
    devices = (await (await api.get("/api/devices")).json())["devices"]
    assert len(devices) == 1


async def test_power_cycle_keeps_last_speed(api):
    await api.post("/api/demo")
    await api.post("/api/set", json={"address": DEMO_ADDRESS, "speed": 6})
    await api.post("/api/set", json={"address": DEMO_ADDRESS, "power": False})
    r = await api.post("/api/set", json={"address": DEMO_ADDRESS, "power": True})
    assert (await r.json())["speed"] == 6


async def test_static_served(api):
    r = await api.get("/")
    assert r.status == 200
    assert "Tion 3S" in await r.text()
    assert (await api.get("/app.js")).status == 200
    assert (await api.get("/style.css")).status == 200