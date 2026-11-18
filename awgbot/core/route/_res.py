"""_res.py — таблицы nftables, файлы, юниты и скрипты, которые называет модуль route
(владельцы — `proto/owners.toml`)."""
from __future__ import annotations

from typing import Final

# таблицы
FAMILY: Final = "inet"
TABLE: Final = "awg_bot_route"                           # маркировка транзита
LANMAP: Final = "awg_lan_map"                            # адреса в туннеле локальных сетей шлюзов

# резолвер пользователей: файл списков доменов называет окружение юнита (`Paths.dnsmasq_conf`)
CONF_DIR: Final = "/etc/dnsmasq.d"                       # каталог, который резолвер читает целиком
PINNED: Final = "/etc/systemd/system/awg-bot-routing.service"   # обвязка транзита закреплена на хосте
RESOLVER_UNIT: Final = "dnsmasq.service"
RESOLVER_PACKAGE: Final = "dnsmasq"

# резолвер гостевой зоны: копию списков, с которыми он поднят, кладёт юнит перезапуска зоны
# (root) под этим именем в каталог состояния зоны (`Paths.dns_applied`) — гостю он только на чтение
ZONE_APPLIED: Final = "dnsmasq-rf.applied"

# снимок наученных адресов транзита в каталоге состояния службы хоста
LEARNED: Final = "route-learned.json"

# скрипты поставки развёртывания обвязки
HOST_SCRIPT: Final = "routing-host-setup.sh"
LINK_SCRIPT: Final = "routing-link-setup.sh"

# линк пары серверов: правило с него — в таблицу фичи (интерфейс ведёт `link`)
PAIR_LINK: Final = "awgpair"
