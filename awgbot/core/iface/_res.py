"""_res.py — ресурсы хоста, которые называет модуль iface (владельцы — `proto/owners.toml`).

Каталог конфигов AWG задаёт окружение юнита (`Paths.awg_dir`); здесь — имена внутри него,
каталоги моделей интерфейсов сервера и принятых в них конфигов в каталоге состояния службы хоста и юнит интерфейса.
"""
from __future__ import annotations

import re
from typing import Final

PSK_NAME: Final = "wireguard_psk.key"            # общий ключ сервера в каталоге AWG (кладёт `awg-server-init.sh`)
MODELS: Final = "iface"                          # модели интерфейсов сервера: `<state>/iface/<имя>.json`, 0600 в 0700
# принятый в модель конфиг байт в байт и запись приёма: `<state>/iface-prev/<имя>.conf` и `<имя>.json`, 0600 в 0700
# (до записи модели — с хвостом `.next`) —
# не в каталоге конфигов AWG (тот — набор конфигов туннелей) и не рядом с моделями (их перечень — файлы `*.json`)
PREV: Final = "iface-prev"
UNIT: Final = "awg-quick@{}"                     # юнит интерфейса сервера
SCRIPT: Final = "awg-server-init.sh"             # скрипт поставки: интерфейс сервера с нуля
# линки: слота (`awglink`, `awglink2`…) и прежних выпусков (`awgpair`, `awgrsv`, `awgq`) — не интерфейсы сервера:
# их конфиги ведут скрипты `link` и `zone`, и файлом они остаются
LINK_NAME: Final = re.compile(r"awg(?:link|pair|rsv|q)[A-Za-z0-9_.-]*")
WORDS: Final = frozenset({"all", "interfaces"})  # слова программы `awg`: по форме — имена, а значат «все интерфейсы»
