"""Помощники тестов порции «адреса локальных сетей в туннеле» (`agent/slots/lanmap/**`, сторона хоста таблицы
адресов) поверх общего стенда (`tests5/slots/_make.py`, его не правим).

Что из договора:
- пространство адресов в туннеле — настройка `app.routing.lan_space` (`model.LAN_SPACE`, умолчание
  `10.240.0.0/12`); у каждого слота — свой префикс /16 пространства, шестнадцатый /16 — служебный
  (`core/route/model.py`: `LAN_SLOT_MAX = 15`, `LanPrefix` — «его /16 в пространстве адресов»); адрес в туннеле
  подсети — та же подсеть в префиксе слота (`LanEntry.twin` — «та же подсеть в префиксе слота»): младшие 16 бит
  настоящей подсети ложатся в префикс слота; слот `N` — `N`-й /16 пространства (как у шлюзов 4.2.0, чьи
  `lan_virtual` должны совпасть);
- таблицу ставит `route.lanmap_put(entries, space, prefixes)` образом целиком (`LanEntry{slot, link, real, twin}`,
  `LanPrefix{slot, prefix}`); есть ли она в ядре — `route.lanmap_present()`;
- проблемы пространства (`Space.problem`): `format` — настройка не /12 частного диапазона; `users` — задевает
  подсеть пользователей (`peers.ifaces`); `links` — подсеть линка; `service` — служебный адрес (резолвер
  администратора `resolver.admin().addr`, адрес перехвата `resolver.model.INTERCEPT_ADDR`) внутри пространства вне
  служебного /16.

Догадки (правятся здесь на стыке):
- резолвер, который получит шлюз с VPN-транзитом (`Lan.resolver`), модуль читает `resolver.users()` (II.10.1:
  «`resolver_addr` → чтение `resolver.users()`»): общий стенд его не программирует — `prime` ставит ответ;
- в отказе `lan_refused` перечень `data.refused` — записи `LanRefused` либо их словари (провод): `entries_of`
  читает оба вида.
"""
from __future__ import annotations

import ipaddress
from typing import Any, Iterable

from awgbot.agent.resolver.model import Users
from awgbot.proto.types import Addr4

from .._make import Slots, link_name

SPACE = "10.240.0.0/12"


def prime(w: Any) -> Any:
    """Ответы нижних, которых общий стенд не даёт, а чтениям локальных сетей нужны."""
    w.low.resolver.answer_with("users", lambda: Users(dns1=Addr4("10.8.0.1"), dns2=None, own=Addr4("10.8.0.1"),
                                                      mode="private", decision="none", installed=True,
                                                      listen=[Addr4("10.8.0.1")], active=True))
    return w


class LanSlots(Slots):
    """Общий стенд, у которого ответы `prime` стоят до сборки (шаги старта модуля могут читать их сразу)."""

    def _build(self) -> None:
        prime(self)
        super()._build()


def prefix(n: int, space: str = SPACE) -> str:
    """Префикс /16 слота `n` в пространстве."""
    sp = ipaddress.IPv4Network(space)
    return str(ipaddress.IPv4Network((int(sp.network_address) + ((n - 1) << 16), 16)))


def twin(n: int, real: str, space: str = SPACE) -> str:
    """Адрес в туннеле подсети `real` слота `n`: младшие 16 бит — в префикс слота."""
    net = ipaddress.IPv4Network(real)
    base = int(ipaddress.IPv4Network(prefix(n, space)).network_address)
    return str(ipaddress.IPv4Network((base | (int(net.network_address) & 0xFFFF), net.prefixlen)))


def lan_puts(w: Any) -> list[dict[str, Any]]:
    """Вызовы `route.lanmap_put` из журнала стенда."""
    return w.trail.of("route.lanmap_put")


def image(call: dict[str, Any]) -> set[tuple[int, str, str, str]]:
    """Записи одного `lanmap_put`: (слот, линк, настоящая, двойник) — без порядка: образ, а не список."""
    return {(int(e.slot), str(e.link), str(e.real), str(e.twin)) for e in call["entries"]}


def prefixes(call: dict[str, Any]) -> dict[int, str]:
    return {int(p.slot): str(p.prefix) for p in call["prefixes"]}


def entry(n: int, real: str, space: str = SPACE) -> tuple[int, str, str, str]:
    return (n, link_name(n), real, twin(n, real, space))


def entries_of(refused: Iterable[Any]) -> list[tuple[str, str]]:
    """(как прислали, почему) из перечня отказов — объектов `LanRefused` или их словарей."""
    out = []
    for r in refused:
        if isinstance(r, dict):
            out.append((r["entry"], r["why"]))
        else:
            out.append((r.entry, r.why))
    return out


def policy_slots(w: Any) -> list[int]:
    """Слоты, чьи таблицы поставлены портом `Policy.put`, по порядку."""
    return [int(a["route"].slot) for a in w.trail.of("policy.put")]


__all__ = ["LanSlots", "SPACE", "entries_of", "entry", "image", "lan_puts", "policy_slots", "prefix", "prefixes", "prime", "twin"]
