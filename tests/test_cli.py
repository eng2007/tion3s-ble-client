import pytest

from tion3s.cli import format_state, main
from tion3s.protocol import AirIntake, parse_state


def test_set_dry_run_golden(capsys):
    rc = main(["set", "--speed", "3", "--temp", "20", "--intake", "outdoor",
               "--heater", "on", "--power", "on", "--sound", "on", "--dry-run"])
    out = capsys.readouterr().out
    assert rc == 0
    assert "3D 02 03 14 02 0B 01" + " 00" * 12 + " 5A" in out


def test_time_dry_run_structure(capsys):
    rc = main(["time", "--dry-run"])
    out = capsys.readouterr().out.strip().splitlines()[-1]
    frame = bytes(int(b, 16) for b in out.split())
    assert rc == 0 and len(frame) == 20
    assert frame[0] == 0x3D and frame[1] == 0x03 and frame[19] == 0x5A


def test_set_requires_address_without_dry_run():
    with pytest.raises(SystemExit) as exc:
        main(["set", "--speed", "3"])
    assert exc.value.code == 2


def test_format_state_russian():
    buf = bytearray(20)
    buf[0], buf[1], buf[19] = 0x3D, 0x10, 0x5A
    buf[2] = 0x23
    buf[3] = 20
    buf[4] = 0x0B
    buf[8] = 0xFB
    buf[9], buf[10] = 0x2C, 0x01
    buf[13] = 3
    text = format_state(parse_state(bytes(buf)), "AA:BB")
    assert "скорость: 3" in text
    assert "улица" in text
    assert "вход -5 °C" in text
    assert "300 дн. (83%)" in text
    assert "EC03" in text


def test_reset_filters_dry_run(capsys):
    main(["set", "--speed", "2", "--temp", "10", "--intake", "room",
          "--power", "on", "--heater", "off", "--sound", "off",
          "--reset-filters", "--dry-run"])
    out = capsys.readouterr().out.strip().splitlines()[-1]
    frame = bytes(int(b, 16) for b in out.split())
    assert frame[7] == 0x02