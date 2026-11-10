"""net.py — интерфейсы внутри пространства зоны: счётчики пиров и снятие
стороны линка слота.

В пространство зоны входит программа `ip` (`ip netns exec`, `ip -n`), как и
скрипт зоны; имя пространства — константа core. Имя интерфейса — только из
тех, что в зоне бывают: сторона линка слота (`awglink`, `awglink2`… — имена
раздаёт скрипт зоны по номеру слота) и клоны интерфейсов основы, названные в
состоянии зоны (`state.json` пишет скрипт при подъёме клонов). Иное имя —
`invalid` до запуска программы: чтением зоны не опросить произвольный
интерфейс, действием — не снять клон или veth.
"""
from __future__ import annotations

import json
import re
from typing import Any, Final

from awgbot.common import timeouts
from awgbot.core.os import awgdump as dump
from awgbot.core.iface.model import PeerState
from awgbot.core.os.host import Host, scrub, tail
from awgbot.proto.errors import ApiError, invalid
from awgbot.proto.types import SHAPES, IfName

SHOW_S: Final = timeouts.LOCAL_READ - 1.0             # чтение счётчиков: класс «чтение», ответ успевает уйти
DEL_S: Final = 10.0
_ANY: Final = frozenset(range(256))
# сторона линка слота в зоне: слот 1 — `awglink`, дальше с номером (как называет скрипт зоны)
_SLOT_LINK: Final = re.compile(r"awglink(?:[2-9]|[1-9][0-9])?")


def slot_link(iface: str) -> bool:
    return _SLOT_LINK.fullmatch(iface) is not None


def clones(host: Host, state_path: str) -> frozenset[str]:
    """Клоны, поднятые в зоне, — со слов её состояния (`ifaces`, у прежнего
    состояния — `iface`). Файла нет или он не разобран — клонов нет."""
    try:
        got: Any = json.loads(host.read(state_path).decode("utf-8", "replace"))
    except (OSError, ApiError, ValueError):
        return frozenset()
    if not isinstance(got, dict):
        return frozenset()
    names = str(got.get("ifaces") or got.get("iface") or "").split()
    return frozenset(n for n in names if SHAPES[IfName](n) and n not in ("all", "interfaces"))


def iface_show(host: Host, zone: str, state_path: str, iface: str) -> tuple[PeerState, ...]:
    if not (slot_link(iface) or iface in clones(host, state_path)):
        raise invalid("iface", "unknown")
    try:
        done = host.run(["ip", "netns", "exec", zone, "awg", "show", iface, "dump"], timeout=SHOW_S, ok=_ANY)
    except ApiError as e:
        # вывод начинается с закрытого ключа интерфейса: хвост, собранный хостом по сроку, в отказ не идёт
        raise ApiError(e.name, {k: v for k, v in e.data.items() if k != "tail"}) from None
    if done.code != 0:
        # интерфейса или самого пространства нет — отказ, а не «пиров нет»: счётчик не прочитан
        raise ApiError("failed", {"cmd": "awg", "code": done.code, "tail": tail(scrub(done.err))})
    return dump.parse(done.out)


def link_del(host: Host, zone: str, iface: str) -> bool:
    if not slot_link(iface):
        raise invalid("iface", "shape")
    done = host.run(["ip", "-n", zone, "link", "del", iface], timeout=DEL_S, ok=_ANY)
    if done.code == 0:
        return True
    # не снялся: нет его (или самого пространства) — снимать нечего; есть — отказ
    if host.run(["ip", "-n", zone, "link", "show", "dev", iface], timeout=SHOW_S, ok=_ANY).code != 0:
        return False
    raise ApiError("failed", {"cmd": "ip", "why": "link_del", "code": done.code, "tail": tail(done.err or done.out)})
