"""_res.py — ресурсы хоста, которые называет модуль lan (владельцы — `proto/owners.toml`).

Помощники локальной сети (`awg-lan-*.sh`) кладёт скрипт обвязки шлюза; их полные пути — в
перечне хоста (`core/os/programs.py`), запускаются ровно они.
"""
from __future__ import annotations

from typing import Final

from awgbot.core.os.programs import LAN_DOMAIN, LAN_LISTS, LAN_SERVICES

VAR_DIR: Final = "/var/lib/awg-gw"                    # состояние обвязки шлюза: входные файлы помощников
FEED_DIR: Final = f"{VAR_DIR}/feed"                   # фиды, привезённые каналом линка
LISTS_STATUS: Final = f"{VAR_DIR}/lists.status"       # итог последнего прогона помощника списков
OWN_LISTS_NEW: Final = f"{VAR_DIR}/own-lists.new"     # полный список для `sync`
OWN_FILL_NEW: Final = f"{VAR_DIR}/own-fill.new"       # домены для `fill`
SERVICES_NEW: Final = f"{VAR_DIR}/peer-services.conf.new"
DNSMASQ_D: Final = "/etc/awg-gw/dns/conf.d"         # дополнения своего экземпляра резолвера шлюза (awg-gw-dns.service)
DNS_UNIT: Final = "awg-gw-dns.service"               # юнит своего экземпляра резолвера шлюза
VPN_FEED: Final = "awg-gw-vpn-feed.conf"                         # фид доменов
OWN_FILES: Final = ("awg-gw-vpn-user.conf", "awg-gw-ru-user.conf")   # свои списки: в туннель, напрямую
SYNC_MARK: Final = "# awg-lan-domain: sync"           # метка в шапке помощника своих списков: умеет полный список
SERVICES_OWNER: Final = "# awg-bot (шлюз): сервисы соседних сетей. Владелец — awg-lan-services.sh."

__all__ = ["LAN_DOMAIN", "LAN_LISTS", "LAN_SERVICES", "VAR_DIR", "FEED_DIR", "LISTS_STATUS", "OWN_LISTS_NEW",
           "OWN_FILL_NEW", "SERVICES_NEW", "DNSMASQ_D", "DNS_UNIT", "OWN_FILES", "VPN_FEED", "SYNC_MARK", "SERVICES_OWNER"]
