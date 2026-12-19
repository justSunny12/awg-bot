"""gateway.py — причины отказа шлюза и их порядок."""
from __future__ import annotations

from typing import Final, Iterator

from ..source import interfaces
from ..source.interfaces import GW_UNIT, setting
from . import dns
from .common import PLUMBING, About, conf, moves, recovery, space, table, unknown
from .frame import Check, Code

_TABLE: Final = "100"                                   # номер таблицы аплинка, когда юнит его не называет


def cfgtxn(a: About) -> Iterator[str]:
    """Настройки сервера применяются: документом или одной обвязкой — тогда файла нет, а юнит ещё поднимается."""
    yield from moves("cfgtxn")(a)
    if a.units[PLUMBING].active == "activating":
        yield PLUMBING


def tables(a: About) -> Iterator[str]:
    raw = (interfaces.gateway(a.site.conf, a.site.tree).unit_env or {}).get("UPLINK_TABLE") or _TABLE
    if not (raw.isascii() and raw.isdecimal() and table(int(raw))):
        yield raw


def iface(a: About) -> Iterator[str]:
    """Линк, аплинк и юнит обвязки: имена и каталог у всех одни. Прочие параметры 5.0.0 берёт из самого юнита."""
    found, where = interfaces.gateway(a.site.conf, a.site.tree), a.site.awg_dir
    if setting(a.site.conf, "app.gateway.unit", GW_UNIT) != GW_UNIT:
        yield "app.gateway.unit"                         # у 5.0.0 имя юнита одно
    if found.link is None:
        yield f"{where}/{found.link_name}.conf"
    if found.uplink_name and found.uplink is None:
        yield f"{where}/{found.uplink_name}.conf"
    if found.unit_env is None:
        yield PLUMBING
        return
    if found.unit_conf != f"{where}/{found.link_name}.conf":
        yield f"{PLUMBING}: ExecStart"
    if found.unit_env.get("LINK_IF", interfaces.LINK_IF) != found.link_name:
        yield f"{PLUMBING}: LINK_IF"


def drop_ins(a: About) -> tuple[str, ...]:
    return interfaces.gateway(a.site.conf, a.site.tree).drop_ins


CHECKS: Final[tuple[tuple[Code, Check[About]], ...]] = (
    ("uplink", moves("uplink")), ("update", moves("update")), ("rekey", moves("rekey")), ("join", moves("join")),
    ("cfgtxn", cfgtxn), ("space", space), ("unknown", unknown), ("conf", conf), ("table", tables), ("iface", iface),
    ("omv", dns.shared), ("dns_busy", dns.busy), ("recovery", recovery))
