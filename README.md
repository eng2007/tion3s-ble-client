# tion3s-ble-client

ПК-клиент на Python для просмотра состояния и управления бризером Tion 3S по Bluetooth Low Energy. Проект не аффилирован с производителем; Tion — товарный знак его правообладателя.

## Возможности

- поиск совместимых BLE-устройств;
- просмотр состояния и мониторинг;
- управление питанием, скоростью, забором воздуха, нагревом, температурой и звуком;
- локальный веб-интерфейс и полностью автономный деморежим;
- CLI `--dry-run` для просмотра кадров без Bluetooth-подключения.

## Установка

Требуется Python 3.11+ и Bluetooth LE-адаптер. Команды ниже проверялись в Windows PowerShell:

```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install -e ".[dev]"
```

## Использование

Демонстрационный режим не обращается к Bluetooth и подходит для первого запуска:

```powershell
.\.venv\Scripts\tion3s ui --demo
```

Для реального устройства сначала найдите адрес и подставьте его вместо `BLE_ADDRESS`:

```powershell
.\.venv\Scripts\tion3s scan
.\.venv\Scripts\tion3s status --address 'BLE_ADDRESS'
.\.venv\Scripts\tion3s set --address 'BLE_ADDRESS' --power on --speed 3 --intake outdoor --heater on --temp 20
```

Используйте адрес именно своего устройства. Для проверки формирования команды без подключения:

```powershell
.\.venv\Scripts\tion3s set --speed 3 --temp 20 --intake outdoor --heater on --power on --dry-run
```

## Проверка

```powershell
.\.venv\Scripts\python -m pytest -q
```

Тесты используют фальшивый BLE-клиент и деморежим; реальное устройство, сеть и прошивки не требуются. Проверены разбор кадров, клиент, CLI и локальный веб-интерфейс. Поведение с конкретным физическим устройством зависит от его версии ПО и Bluetooth-окружения и должно проверяться владельцем устройства.

## Лицензия

Исходный код этого репозитория распространяется по [MIT License](LICENSE).
