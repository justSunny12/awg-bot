"""_res.py — каталоги, файлы, юниты, пользователь и таблицы, которые называет модуль zone
(владельцы — `proto/owners.toml`). Имена пространств зоны и зондов задаёт окружение службы
хоста (`Paths.zone_ns`, `Paths.quo_ns`); каталоги частей и свои каталоги — тоже
(`Paths.agent_data`, `Paths.agent_conf`, `Paths.bot_conf`, `Paths.core_conf`, `Paths.open_dir`,
`Paths.run_dir`, `Paths.state`)."""
from __future__ import annotations

from typing import Final

SCRIPT: Final = "reserve-zone-setup.sh"           # скрипт зоны в каталоге скриптов поставки
GUEST_USER: Final = "awg-guest"                   # пользователь гостевого экземпляра (его заводит скрипт зоны)
GUEST_UNIT: Final = "awg-bot-guest.service"
RUN_DIR: Final = "/run/awg-bot-guest"             # хранилище гостя в памяти
VAR_DIR: Final = "/var/lib/awg-bot-guest"         # диск гостя: снимок реплики и журнал данных под его ключом
# состояние зоны (файл итога скрипта зоны, stderr процесса открытия) — каталог службы хоста в её каталоге
# времени работы (`Paths.run_dir`, root, 0700): ни агент, ни гость туда не пишут и ссылку не подложат
STATE_DIR: Final = "zone"
STATE_FILE: Final = "state.json"
NETNS_DIR: Final = "/run/netns"                   # файлы именованных пространств (`ip netns add`)
TG_VETH: Final = "awggx-n"                        # veth выхода агентов шлюзов в Telegram — сторона зоны
LINKS: Final = "zone/links"                       # стороны постоянных линков шлюзов основы — в каталоге состояния
                                                  # службы хоста (root, 0700): закрытые ключи сторон
PSK_NAME: Final = "wireguard_psk.key"             # общий ключ сервера в каталоге конфигов клона (его читает гость)
CLONE_DIR: Final = "awg"                          # каталог конфигов клонов в хранилище гостя
DB_FILE: Final = ("data", "bot.db")               # база гостя в хранилище
REP_FILE: Final = "rep.bin"                       # снимок реплики на диске гостя
WEBHOOK_FILE: Final = "webhook.json"              # вебхук гостя в хранилище
WEBHOOK_KEY: Final = "webhook.key"                # сертификат вебхука гостя в хранилище
WEBHOOK_CRT: Final = "webhook.crt"

# процесс открытия резерва
OPEN_UNIT: Final = "awg-bot-rsvopen"              # имя юнита: по нему служба хоста узнаёт процесс и даёт ему класс `open`
OPEN_SERVICE: Final = f"{OPEN_UNIT}.service"
OPEN_WAIT_NOTE: Final = "rsvopen.wait"            # запись пути второй строки — над каталогом входа
OPEN_ERR: Final = "rsvopen.err"                   # stderr процесса открытия — в состоянии зоны
AGENT_SECRETS: Final = "secrets.env"              # файл секретов агента в его каталоге настроек: процессу открытия закрыт
RESERVE_PKG: Final = "reserve/guest.pkg"          # пакет второй стороны в каталоге данных агента — процессу на чтение
RESERVE_JRN: Final = "reserve/jrn"                # её журнал там же — на чтение

# зонды кворума: каталог конфигов роли сервера — в каталоге состояния службы хоста (`Paths.state`), шлюза — свой
QUO_SERVER: Final = "quorum"
QUO_GATEWAY: Final = "/var/lib/awg-gw/quorum"
QUO_TABLE: Final = "awg_quo"
QUO_PREFIX: Final = "awgq"                        # имена интерфейсов зондов
