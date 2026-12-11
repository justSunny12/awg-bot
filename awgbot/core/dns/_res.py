"""_res.py — таблицы nftables, файлы, юниты и скрипты, которые называет модуль dns
(владельцы — `proto/owners.toml`)."""
from __future__ import annotations

from typing import Final

# перехват DNS пользователей и отказ DoT: таблицу ставит скрипт обвязки хоста
FAMILY: Final = "inet"
DNS_TABLE: Final = "awg_bot_dns"
HOST_SCRIPT: Final = "routing-host-setup.sh"
ROUTING_PINNED: Final = "/etc/systemd/system/awg-bot-routing.service"   # обвязка закреплена на хосте (юнит — `route`)

# резолвер пользователей: свой экземпляр dnsmasq (юнит `awgbot-dns`), как в awg-resolver-setup.sh
USERS_SCRIPT: Final = "awg-resolver-setup.sh"
USERS_DIR: Final = "/etc/awgbot-dns"
USERS_UNIT: Final = "awgbot-dns"                           # как в awg-resolver-setup.sh; окружением не переопределяется
USERS_CONF: Final = USERS_DIR + "/conf.d/awgbot-resolver.conf"   # адреса, апстримы, защиты
INTERCEPT_CONF: Final = USERS_DIR + "/conf.d/awgbot-intercept.conf"   # адреса перехвата обвязки (нет адресов — нет файла)

# резолвер администратора: свой экземпляр dnsmasq
ADMIN_SCRIPT: Final = "awg-admin-dns-setup.sh"
ADMIN_DIR: Final = "/etc/awgbot-admin-dns"                 # как в awg-admin-dns-setup.sh
ADMIN_CONF: Final = ADMIN_DIR + "/dnsmasq.conf"
RECORDS_DIR: Final = ADMIN_DIR + "/records.d"
RECORDS: Final = RECORDS_DIR + "/awg-smb.conf"
ADMIN_UNIT: Final = "awgbot-admin-dns"
RECORDS_MARK: Final = "dns-records.pending"                # отметка хода постановки записей в каталоге состояния
