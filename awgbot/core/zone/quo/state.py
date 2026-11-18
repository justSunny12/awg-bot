"""state.py — состояние зондов: пространство, интерфейсы зондов в нём, лежит ли конфиг каждого,
возраст рукопожатия.

Интерфейсы — по выводу `ip -o link show` в пространстве (второе поле строки `N: имя: …`, только
имена зондов); рукопожатие — `awg show <имя> latest-handshakes` (ноль — не было). Конфиг,
который лежит в каталоге роли, а интерфейса в пространстве нет, — тоже строка ответа
(`up=False`): так вызывающий видит зонд, который надо поднять заново. Пространства нет —
интерфейсов нет.
"""
from __future__ import annotations

import re
from typing import Callable, Final

from awgbot.core.os.host import Host
from awgbot.core.zone._res import NETNS_DIR
from awgbot.core.zone.model import QUO_IFACES, QuoIface, QuoState
from awgbot.core.zone.quo.conf import PREFIX
from awgbot.core.zone.quo.steps import Steps
from awgbot.core.zone.quo.table import listed
from awgbot.proto.types import SHAPES, IfName

_NUMBER: Final = re.compile(r"[0-9]+")


def ns_path(ns: str) -> str:
    return f"{NETNS_DIR}/{ns}"


def probe_ifaces(steps: Steps) -> list[str]:
    """Интерфейсы зондов в пространстве — по выводу `ip -o link show`, ошибки программы не в счёт."""
    done = steps.nsx("ip", "-o", "link", "show", out=False, err=False)
    names: list[str] = []
    for line in done.out.split("\n"):
        fields = line.split(": ")
        if len(fields) > 1 and fields[1].startswith(PREFIX) and fields[1] not in names:
            names.append(fields[1])
    return names


def report(steps: Steps, host: Host, folder: str, wall: Callable[[], float]) -> QuoState:
    if not host.exists(ns_path(steps.ns)):
        return QuoState(False, ())
    out: list[QuoIface] = []
    for name in probe_ifaces(steps):
        if not SHAPES[IfName](name) or len(out) >= QUO_IFACES:
            continue
        shown = steps.nsx("awg", "show", name, "latest-handshakes", out=False, err=False).out
        fields = shown.split("\n", 1)[0].split()
        seen = fields[1] if len(fields) > 1 else ""
        age = max(0, int(wall()) - int(seen)) if seen and seen != "0" and _NUMBER.fullmatch(seen) else None
        out.append(QuoIface(IfName(name), host.regular(f"{folder}/{name}.conf"), True, age))
    up = {i.name for i in out}
    for path in listed(host, folder, ".conf"):
        name = path.rsplit("/", 1)[1][:-len(".conf")]
        if name.startswith(PREFIX) and SHAPES[IfName](name) and name not in up and len(out) < QUO_IFACES:
            out.append(QuoIface(IfName(name), True, False, None))
    return QuoState(True, tuple(out))
