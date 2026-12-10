"""Догадки тестов модуля `dns` о том, чего договор не называет, — одним местом.

Договор называет операции, ответы, коды исполнителей (строки причин скриптов поставки) и формы записей. Не
называет — и тесты берут отсюда (пути и имена — по скриптам поставки `install/`):
- таблица перехвата — `inet awg_bot_dns`; ставит её генератор обвязки `routing-host-setup.sh`
  (`INTERCEPT_SCRIPT`); «обвязка закреплена» — юнит `DEPLOYED_UNIT` в каталоге systemd;
- резолвер пользователей: конфиг `USERS_CONF` (строки `listen-address=…`), служба `awgbot-dns`,
  скрипт `awg-resolver-setup.sh`;
- резолвер администратора: каталог `ADMIN_DIR`, конфиг `ADMIN_CONF` (`listen-address=…`,
  `server=…`), служба `ADMIN_UNIT`, скрипт `awg-admin-dns-setup.sh`; файл записей —
  тесты его не называют, а находят как новый или изменённый файл под `ADMIN_DIR` и `/etc`;
- вопросы своему резолверу — программа `dig`, обзор mDNS — `avahi-browse` (вывод `-p` без
  поиска по базе имён, `-k`, как в 4.2: тип сервиса в строке — как объявлен, `_smb._tcp`;
  `SMB_TYPE`).
"""
from __future__ import annotations

from typing import Any

INTERCEPT = "inet awg_bot_dns"
INTERCEPT_SCRIPT = "routing-host-setup.sh"
DEPLOYED_UNIT = "/etc/systemd/system/awg-bot-routing.service"
USERS_CONF = "/etc/awgbot-dns/conf.d/awgbot-resolver.conf"
USERS_SCRIPT = "awg-resolver-setup.sh"
ADMIN_DIR = "/etc/awgbot-admin-dns"
ADMIN_CONF = ADMIN_DIR + "/dnsmasq.conf"
ADMIN_UNIT = "awgbot-admin-dns"
ADMIN_SCRIPT = "awg-admin-dns-setup.sh"
DIG = "dig"
AVAHI = "avahi-browse"
SMB_TYPE = "_smb._tcp"                         # тип сервиса в строке обзора (`-k`: без перевода словами базы)


def service(system: Any, state: str | None) -> None:
    """Ответ systemd о состоянии службы обоими путями, которыми его спрашивают (`is-active` и
    `show`): `active`, `inactive` или `None` — systemd не отвечает."""
    if state is None:
        system.program("systemctl", code=1, err="Failed to connect to bus: No such file or directory\n")
        return
    code = 0 if state == "active" else 3
    system.program("systemctl", out=f"{state}\n", code=code, has=["is-active"])
    system.program("systemctl", out=f"ActiveState={state}\nUnitFileState=enabled\nResult=success\n",
                   has=["show"])


__all__ = ["INTERCEPT", "INTERCEPT_SCRIPT", "DEPLOYED_UNIT", "USERS_CONF", "USERS_SCRIPT", "ADMIN_DIR", "ADMIN_CONF",
           "ADMIN_UNIT", "ADMIN_SCRIPT", "DIG", "AVAHI", "SMB_TYPE", "service"]
