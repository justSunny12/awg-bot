"""_res.py — таблицы nftables, файлы, юниты и скрипты, которые называет модуль route
(владельцы — `proto/owners.toml`)."""
from __future__ import annotations

from typing import Final

# таблицы
FAMILY: Final = "inet"
TABLE: Final = "awg_bot_route"                           # маркировка транзита
LANMAP: Final = "awg_lan_map"                            # адреса в туннеле локальных сетей шлюзов

# резолвер пользователей — свой экземпляр dnsmasq (как в awg-resolver-setup.sh): имена фиксированы, как у
# резолвера администратора, — окружение юнита их не переопределяет (скрипт резолвера их тоже не берёт)
MAIN_CONF: Final = "/etc/awgbot-dns/dnsmasq.conf"        # главный файл экземпляра: юнит запускает его
CONF_DIR: Final = "/etc/awgbot-dns/conf.d"               # каталог дополнений, который главный файл читает целиком
LISTS_CONF: Final = CONF_DIR + "/awgbot-routing.conf"    # файл списков доменов в каталоге дополнений
RESOLVER_UNIT: Final = "awgbot-dns"                      # служба экземпляра: перезапуск после записи списков
PINNED: Final = "/etc/systemd/system/awg-bot-routing.service"   # обвязка транзита закреплена на хосте
RESOLVER_PACKAGE: Final = "dnsmasq-base"                 # только программа: системной службы dnsmasq этот пакет не ставит

# снимок наученных адресов транзита в каталоге состояния службы хоста
LEARNED: Final = "route-learned.json"

# скрипты поставки развёртывания обвязки
HOST_SCRIPT: Final = "routing-host-setup.sh"
LINK_SCRIPT: Final = "routing-link-setup.sh"
