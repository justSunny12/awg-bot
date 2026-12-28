"""remarks.py — замечания при запуске модуля firewall.

- `filter_off` — фильтр входа выключен: вход снаружи не ограничен (из туннеля — по постоянному правилу).
  Других замечаний модуля тогда нет, кроме `nftables_on`;
- `open_unresolved` — вход снаружи открыт всем: имена списка не разрешаются; `open_empty` — открыт всем:
  адресов в списке нет;
- `unresolved` — имена списка не разрешаются (данные: `names` — через запятую);
- `no_listen_port` — в таблице нет порта ни одного интерфейса AWG;
- `rival_ufw`, `rival_firewalld` — на хосте второй владелец правил;
- `nftables_on` — служба nftables дистрибутива включена на автозагрузку: при старте и обновлении пакета она
  стирает все правила хоста. Таблицу защиты вернёт свой юнит, правила других программ — никто. Выключает её
  только установка из терминала, обновление чужую службу не трогает — потому о ней говорит замечание. Не
  установлена, выключена или systemd не ответил — замечания нет. Говорится и при выключенном фильтре: служба
  стирает и постоянное правило входа из туннеля, и таблицу целиком — это не второй владелец правил.

Таблица не собралась (факт не узнать) — замечаний о списке и портах нет: без факта их не пишут. Места
строк — по порядку замечаний сервера выпуска 4.2.
"""
from __future__ import annotations

import logging
from typing import Final

from awgbot.agent.firewall._core import Core
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.kernel.wiring import Remark
from awgbot.core.unit.model import ENABLED

log = logging.getLogger("awgbot.agent.firewall")

RANKS: Final = {"filter_off": 20, "open_unresolved": 30, "open_empty": 40, "unresolved": 50, "no_listen_port": 60,
                "rival_ufw": 70, "rival_firewalld": 80, "nftables_on": 90}


def _r(code: str, about: str = "", **data: int | str) -> Remark:
    return Remark(code, RANKS[code], data, about)


def remarks(c: Core) -> tuple[Remark, ...]:
    if not c.enabled():
        return (_r("filter_off"),) + _nftables(c)
    out: list[Remark] = []
    try:
        spec = c.spec()
        host, a = spec.host, spec.allowed
        if host.ssh_open and a.bad:
            out.append(_r("open_unresolved"))
        elif host.ssh_open:
            out.append(_r("open_empty"))
        if a.bad:
            names = ", ".join(a.bad)
            out.append(_r("unresolved", names, names=names))
        if not host.udp_ports:
            out.append(_r("no_listen_port"))
    except HostRefused as e:
        log.warning("замечания при запуске: таблица файервола не собрана: %s", e)
    try:
        rivals = c.host.rivals()
        if rivals.ufw:
            out.append(_r("rival_ufw"))
        if rivals.firewalld:
            out.append(_r("rival_firewalld"))
    except HostRefused as e:
        log.warning("замечания при запуске: вторые владельцы правил не узнаны: %s", e)
    return tuple(out) + _nftables(c)


def _nftables(c: Core) -> tuple[Remark, ...]:
    try:
        return (_r("nftables_on"),) if c.host.nftables().file_state in ENABLED else ()
    except HostRefused as e:
        log.warning("замечания при запуске: служба nftables не прочитана: %s", e)
        return ()


__all__ = ["RANKS", "remarks"]
