"""Догадки тестов модуля `route` о том, чего договор не называет, — одним местом.

Договор называет таблицу адресов в туннеле (`inet awg_lan_map`), операции и ответы. Не
называет — и тесты берут отсюда:
- таблицу транзита: тесты её не называют, а находят в ядре по набору (`transit`);
- конфиг резолвера со списками доменов: тесты его не называют, а находят как новый или
  изменённый файл под `/etc` (`changed_files`; каталог дополнений своего экземпляра резолвера
  `CONF_D` у хоста с резолвером есть — его ставит скрипт резолвера); перезапуск резолвера — `systemctl restart`
  его юнита `RESOLVER_UNIT`, проверка — `dnsmasq --test` главным файлом экземпляра `MAIN_CONF`, факт после
  рестарта — главный процесс юнита (`systemctl show -p MainPID`) слушает :53 (`ss -Hlnup`);
- шаги развёртывания (`STEP_PROGRAMS`): вопрос о пакете программы резолвера — `dpkg-query`,
  пакет — `apt-get install … dnsmasq-base`, обвязка хоста —
  `routing-host-setup.sh --apply`, закрепление — `routing-host-setup.sh --install-unit`, линк
  — `routing-link-setup.sh --apply`;
- пинг — программа `ping`, вывод как у iputils (`time=… ms`);
- «обвязка транзита закреплена на хосте» — юнит `PINNED` в каталоге systemd (по нему такт
  возвращает файл списков резолвера, правленный руками).
Перезапуск службы хоста — новая сборка над тем же окружением (`LazyCore`).
"""
from __future__ import annotations

from typing import Any

from tests5.core.fw._nft import Nft
from tests5.core.route._ip import Ip
from tests5.kit.core.client import CoreCaller
from tests5.kit.core.fixtures import LazyCore

LANMAP = "inet awg_lan_map"
T = 100                       # таблица фичи
MARK = 0x1
LINKS = ("awggw1", "awggw2", "awgpair", "awglink")
HOST_SCRIPT = "routing-host-setup.sh"
LINK_SCRIPT = "routing-link-setup.sh"
STEP_PROGRAMS = {"unit": "dpkg-query", "apt": "apt-get", "host": HOST_SCRIPT, "pin": HOST_SCRIPT, "link": LINK_SCRIPT}
PINNED = "/etc/systemd/system/awg-bot-routing.service"
RESOLVER_UNIT = "awgbot-dns"
MAIN_CONF = "/etc/awgbot-dns/dnsmasq.conf"
CONF_D = "/etc/awgbot-dns/conf.d"
RESOLVER_PID = 4242


def listener(pid: int, addr: str = "10.8.1.1") -> str:
    """Строка `ss -Hlnup` слушателя :53 процесса `pid`."""
    return f'UNCONN 0 0 {addr}:53 0.0.0.0:* users:(("dnsmasq",pid={pid},fd=5))\n'


DNSMASQ_NFTSET = ("Dnsmasq version 2.90  Copyright (c) 2000-2024 Simon Kelley\n"
                  "Compile time options: IPv6 GNU-getopt DBus no-UBus i18n IDN2 DHCP DHCPv6 no-Lua TFTP "
                  "conntrack ipset nftset auth cryptohash DNSSEC loop-detect inotify dumpfile\n")


def host(system: Any, *, links: tuple[str, ...] = LINKS) -> tuple[Nft, Ip]:
    """Хост сервера для транзита: ядро nft, политика маршрутизации, systemd и резолвер, которые
    соглашаются."""
    nft = Nft(system)
    ip = Ip(system, links=links)
    system.program("systemctl", out="")
    system.program("dnsmasq", out="dnsmasq: syntax check OK.\n")
    system.program("systemctl", out=f"{RESOLVER_PID}\n", args=["show", "-p", "MainPID"])
    system.program("ss", out=listener(RESOLVER_PID))      # экземпляр занял свой адрес
    system.dir(CONF_D)                          # каталог дополнений экземпляра ставит скрипт резолвера
    return nft, ip


def transit(nft: Nft, set_name: str) -> str:
    """Таблица ядра, где стоит набор `set_name` (таблица транзита)."""
    found = [k for k in nft.tables() if set_name in (nft.table(k) or {}).get("sets", {})]
    assert len(found) == 1, f"набор {set_name} в ядре не ровно в одной таблице: {found}"
    return found[0]


def restarted(env: dict[str, str]) -> tuple[LazyCore, CoreCaller]:
    lazy = LazyCore(env)
    return lazy, CoreCaller(lazy, "agent")


def finish(agent: CoreCaller, job: str, kind: str, cap_s: int) -> Any:
    """Исход задания через `job.wait` (по `WAIT_MAX` за вызов, всего — потолок задания)."""
    from awgbot.core.job.model import WAIT_MAX
    for _ in range(cap_s // WAIT_MAX + 2):
        got = agent.call("job.wait", id=job, seconds=WAIT_MAX)
        if got.ran is not None:
            assert got.kind == kind and got.id == job, got
            return got.ran
    raise AssertionError(f"задание {job} не кончилось за потолок {cap_s} с")


def changed_files(before: dict[str, bytes], after: dict[str, bytes]) -> dict[str, bytes | None]:
    """Что поменялось под каталогом: путь → новое содержимое (`None` — файл снят)."""
    out: dict[str, bytes | None] = {p: d for p, d in after.items() if before.get(p) != d}
    out.update({p: None for p in before if p not in after})
    return out


__all__ = ["LANMAP", "T", "MARK", "LINKS", "HOST_SCRIPT", "LINK_SCRIPT", "STEP_PROGRAMS", "PINNED", "RESOLVER_UNIT", "MAIN_CONF", "CONF_D",
           "DNSMASQ_NFTSET", "host", "transit", "restarted", "finish", "changed_files"]
