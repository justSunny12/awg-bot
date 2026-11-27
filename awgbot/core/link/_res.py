"""_res.py — ресурсы хоста, которые называет модуль link (владельцы — `proto/owners.toml`).

Каталог конфигов AWG и каталог скриптов поставки задаёт окружение юнита (`Paths`); здесь —
скрипты, файлы и юниты линков и обвязки шлюза.
"""
from __future__ import annotations

import re
from typing import Final

# скрипты поставки (каталог — `Paths.scripts`)
SLOT_SCRIPT: Final = "routing-link-setup.sh"     # линк слота до шлюза (сервер)
GW_SCRIPT: Final = "routing-gw-setup.sh"         # обвязка шлюза: линк, аплинк, сопряжение, полная обвязка

# сервер: выданные шлюзовые стороны линков слотов (пишет скрипт линка)
SIDE: Final = "/root/gw-{}.conf"

# шлюз: каталог обвязки и её файлы
GW_ETC: Final = "/etc/awg-gw"
GW_STATUS: Final = f"{GW_ETC}/gateway.status"    # итог последнего применения обвязки
ISSUED: Final = f"{GW_ETC}/issued_at"            # метка выпуска применённой конфигурации (секунды эпохи)
CONF_IN: Final = ".conf-in."                     # копии конфигов из аргумента у скрипта обвязки (с ключами)
GW_UNIT: Final = "awg-link-gw.service"           # юнит обвязки: её параметры — строками `Environment=`
UNIT_DIR: Final = "/etc/systemd/system"
LINK_IF: Final = "awglink"                       # интерфейс линка шлюза по умолчанию
UPLINK_IF: Final = "awg0"                        # аплинк шлюза по умолчанию
RSV_IF: Final = "awgrsv"                         # линк к резерву прежних выпусков: аплинком не бывает

# имя линка слота, который ведёт модуль
SLOT_NAME: Final = re.compile(r"awglink[A-Za-z0-9_.-]{0,8}")
