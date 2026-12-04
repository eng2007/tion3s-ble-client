"""Command-line interface for the Tion 3S BLE client."""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys
from datetime import datetime

from bleak.exc import BleakError

from tion3s import protocol as p
from tion3s.client import TionClient, TionError, scan
from tion3s.protocol import AirIntake, DeviceState

INTAKE_LABELS = {AirIntake.ROOM: "комната", AirIntake.MIXED: "смешанный", AirIntake.OUTDOOR: "улица"}
INTAKE_BY_NAME = {"room": AirIntake.ROOM, "mixed": AirIntake.MIXED, "outdoor": AirIntake.OUTDOOR}


def format_state(state: DeviceState, address: str) -> str:
    onoff = lambda b: "вкл" if b else "выкл"
    lines = [
        f"Tion 3S [{address}]",
        f"  Питание: {onoff(state.power)}, скорость: {state.speed}",
        f"  Забор воздуха: {INTAKE_LABELS[state.intake]}",
        f"  Нагрев: {onoff(state.heater_on)}, цель: {state.heater_temp} °C",
        f"  Температура: вход {state.input_temp} °C, выход {state.output_temp} °C",
        f"  Звук: {onoff(state.sound)}",
        f"  Расписание: {'активно' if state.timer_active else 'неактивно'}"
        + (", пресеты есть" if state.presets_on else ""),
        f"  MagicAir: {'подключён' if state.magicair_connected else 'нет'}",
        f"  Фильтр: {state.filter_days} дн. ({state.filter_percent}%)",
        f"  Время прибора: {state.hours:02d}:{state.minutes:02d}",
        f"  Прошивка: {state.firmware_hex} ({state.firmware_version})",
        f"  Ошибка: {state.error or 'нет'}",
    ]
    return "\n".join(lines)


def _hex(frame: bytes) -> str:
    return " ".join(f"{b:02X}" for b in frame)


def _onoff(value: str) -> bool:
    return value == "on"


async def _cmd_scan(args) -> int:
    devices = await scan(timeout=args.timeout, pairing_only=args.pairing_only)
    if not devices:
        print("Устройства Tion не найдены. Бризер должен быть в режиме сопряжения "
              "и находиться рядом (≤ 5 м).")
        return 0
    for d in devices:
        disc = "" if d.discoverable is None else (
            " [режим сопряжения]" if d.discoverable else " [не в режиме сопряжения]")
        print(f"{d.address}  {d.name}  RSSI {d.rssi}{disc}")
    return 0


async def _cmd_status(args) -> int:
    async with TionClient(args.address) as client:
        state = await client.get_state()
    print(format_state(state, args.address))
    return 0


async def _cmd_watch(args) -> int:
    async with TionClient(args.address) as client:
        def show(state: DeviceState) -> None:
            print(datetime.now().strftime("[%H:%M:%S] ")
                  + f"скорость {state.speed}, забор {INTAKE_LABELS[state.intake]}, "
                  + f"нагрев {'вкл' if state.heater_on else 'выкл'} {state.heater_temp} °C, "
                  + f"вход {state.input_temp} °C, выход {state.output_temp} °C, "
                  + f"фильтр {state.filter_days} дн."
                  + (f", ОШИБКА {state.error}" if state.error else ""))
        await client.watch(show, interval=args.interval)
    return 0


def _merge_set_args(state: DeviceState | None, args) -> dict:
    base = {
        "speed": state.speed if state and state.speed else 3,
        "temp": state.heater_temp if state else 20,
        "intake": state.intake if state else AirIntake.OUTDOOR,
        "power": state.power if state else True,
        "heater": state.heater_on if state else False,
        "sound": state.sound if state else True,
    }
    if args.speed is not None:
        base["speed"] = args.speed
    if args.temp is not None:
        base["temp"] = args.temp
    if args.intake is not None:
        base["intake"] = INTAKE_BY_NAME[args.intake]
    if args.power is not None:
        base["power"] = _onoff(args.power)
    if args.heater is not None:
        base["heater"] = _onoff(args.heater)
    if args.sound is not None:
        base["sound"] = _onoff(args.sound)
    return base


async def _cmd_set(args) -> int:
    if args.dry_run and not args.address:
        params = _merge_set_args(None, args)
        frame = p.set_params(**params, reset_filters=args.reset_filters)
        print("(без --address: базовые значения по умолчанию)")
        print(_hex(frame))
        return 0
    async with TionClient(args.address) as client:
        current = await client.get_state()
        params = _merge_set_args(current, args)
        if args.dry_run:
            frame = p.set_params(**params, reset_filters=args.reset_filters)
            print(_hex(frame))
            return 0
        state = await client.set_params(**params, reset_filters=args.reset_filters)
    print(format_state(state, args.address))
    return 0


async def _cmd_time(args) -> int:
    now = datetime.now()
    frame = p.set_time(now.hour, now.minute, now.second)
    if args.dry_run:
        print(_hex(frame))
        return 0
    async with TionClient(args.address) as client:
        state = await client.set_time(now.hour, now.minute, now.second)
    print(f"Установлено время {now.hour:02d}:{now.minute:02d}:{now.second:02d}")
    print(format_state(state, args.address))
    return 0


async def _cmd_ui(args) -> int:
    from aiohttp import web

    from tion3s.web import create_app

    app = create_app(demo=args.demo)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", args.port)
    await site.start()
    url = f"http://127.0.0.1:{args.port}"
    print(f"Интерфейс запущен: {url} (Ctrl+C для остановки)")
    if args.demo:
        print("Включён деморежим: кнопка «Деморежим» добавит виртуальный бризер.")
    if not args.no_browser:
        import webbrowser
        webbrowser.open(url)
    try:
        await asyncio.Event().wait()
    finally:
        await runner.cleanup()
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="tion3s", description="Клиент бризера Tion 3S (BLE)")
    parser.add_argument("-v", "--verbose", action="store_true", help="подробный лог")
    sub = parser.add_subparsers(dest="command", required=True)

    sp = sub.add_parser("scan", help="поиск устройств Tion")
    sp.add_argument("--timeout", type=float, default=5.0)
    sp.add_argument("--pairing-only", action="store_true",
                    help="только устройства в режиме сопряжения")
    sp.set_defaults(func=_cmd_scan)

    for name, help_text in (("status", "текущее состояние"), ("watch", "мониторинг")):
        sp = sub.add_parser(name, help=help_text)
        sp.add_argument("--address", required=True, help="MAC-адрес бризера")
        if name == "watch":
            sp.add_argument("--interval", type=float, default=5.0)
        sp.set_defaults(func=_cmd_status if name == "status" else _cmd_watch)

    sp = sub.add_parser("set", help="установка параметров")
    sp.add_argument("--address", help="MAC-адрес (не нужен для --dry-run)")
    sp.add_argument("--speed", type=int, choices=range(1, 7), metavar="1..6")
    sp.add_argument("--temp", type=int, metavar="0..30", help="целевая температура подогрева")
    sp.add_argument("--intake", choices=sorted(INTAKE_BY_NAME), help="режим забора воздуха")
    sp.add_argument("--power", choices=["on", "off"])
    sp.add_argument("--heater", choices=["on", "off"])
    sp.add_argument("--sound", choices=["on", "off"])
    sp.add_argument("--reset-filters", action="store_true", help="сброс ресурса фильтров")
    sp.add_argument("--dry-run", action="store_true", help="печатать кадр без отправки")
    sp.set_defaults(func=_cmd_set)

    sp = sub.add_parser("time", help="установить время прибора (из часов ПК)")
    sp.add_argument("--address", help="MAC-адрес (не нужен для --dry-run)")
    sp.add_argument("--dry-run", action="store_true")
    sp.set_defaults(func=_cmd_time)

    sp = sub.add_parser("ui", help="графический интерфейс (локальный веб-сервер)")
    sp.add_argument("--port", type=int, default=8321)
    sp.add_argument("--demo", action="store_true", help="разрешить демо-устройство")
    sp.add_argument("--no-browser", action="store_true", help="не открывать браузер")
    sp.set_defaults(func=_cmd_ui)

    return parser


def _configure_console() -> None:
    if sys.platform == "win32":
        import ctypes
        ctypes.windll.kernel32.SetConsoleOutputCP(65001)
        ctypes.windll.kernel32.SetConsoleCP(65001)
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")


def main(argv: list[str] | None = None) -> int:
    _configure_console()
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command in ("set", "time") and not args.dry_run and not args.address:
        parser.error("--address обязателен без --dry-run")
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.WARNING,
        format="%(levelname)s %(name)s: %(message)s",
    )
    try:
        return asyncio.run(args.func(args))
    except TionError as exc:
        print(f"Ошибка: {exc}", file=sys.stderr)
        return 1
    except BleakError as exc:
        print(f"Ошибка Bluetooth: {exc}. Проверьте, что BLE-адаптер подключён и включён.",
              file=sys.stderr)
        return 1
    except OSError as exc:
        print(f"Ошибка: {exc} (порт занят или недоступен?)", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
