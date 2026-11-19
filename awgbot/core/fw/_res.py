"""_res.py — файлы и таблицы nftables, которые называет модуль fw (владельцы — `proto/owners.toml`)."""
from __future__ import annotations

from typing import Final

# таблица файервола хоста: принятая — в файле, который система грузит при старте
RULES_DIR: Final = "/etc/nftables.d"
RULES_FILE: Final = RULES_DIR + "/awg-bot-guard.nft"
MAIN_CONF: Final = "/etc/nftables.conf"                  # общий конфиг nftables: строка `include` каталога выше
NFT_UNIT: Final = "nftables"                             # служба, которая грузит общий конфиг при старте системы
TRIAL_MARK: Final = "fw-host-trial"                      # отметка «шла проба» в каталоге состояния службы хоста

# таблицы сервера
FAMILY: Final = "inet"
GUARD: Final = "awg_bot_guard"                           # файервол хоста
DROP: Final = "awg_bot_drop"                             # блокировки адресов
ACCT: Final = "awg_bot_acct"                             # учёт РФ-трафика

# таблицы шлюза (ставит скрипт обвязки, модуль их читает и правит наборы с динамикой)
GW_GUARD: Final = "awg_gw_guard"
GW_LAN: Final = "awg_lan"
GW_LOCAL: Final = "/etc/awg-gw/firewall.env"             # локальные настройки файервола шлюза
IP_FORWARD: Final = "/proc/sys/net/ipv4/ip_forward"      # пересылка IPv4 в ядре: без неё транзита пользователей нет
