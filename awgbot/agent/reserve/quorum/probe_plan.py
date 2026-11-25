"""probe_plan.py — подсети сервера, пересекающие блок зондов кворума (причины `overlap` выключенного кворума).

Источники — подсети пользователей интерфейсов сервера, сети гостевой зоны из настроек, пространство адресов локальных
сетей шлюзов. Источник, который не ответил, пропускается: пересечение, которого не узнать, кворум не выключает; отказ
источника — строкой журнала `probe_plan_src` (имя источника, тип отказа), раз на эпизод: ответил — эпизод кончился.
Зовётся из транзакции перехода: только чтения памяти соседей и настроек.
"""
from __future__ import annotations

import ipaddress
import logging
import threading
from typing import Callable, Final, Iterable

from awgbot.agent.kernel.conf import Conf
from awgbot.agent.peers import api as peers_api
from awgbot.agent.reserve.model import ZONE_CIDR, ZONE_POOL, ZONE_RF_CIDR, ZONE_TG_CIDR
from awgbot.agent.slots import api as slots_api
from awgbot.agent.wire.quorum.addrs import PROBE_NET
from awgbot.proto.types import Net4

_ZONE: Final = (ZONE_POOL, ZONE_CIDR, ZONE_RF_CIDR, ZONE_TG_CIDR)
_log: Final = logging.getLogger("awgbot.agent.reserve")


def _net(value: object) -> ipaddress.IPv4Network | None:
    # число `ip_network` приняло бы за адрес: сетью считается только строка
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        net = ipaddress.ip_network(value.strip(), strict=False)
    except ValueError:
        return None
    return net if isinstance(net, ipaddress.IPv4Network) else None


class Plan:
    """`lead_needs.Overlaps`: подсети, пересекающие блок зондов, в порядке источников, без повторов."""

    def __init__(self, peers: peers_api.Api, slots: slots_api.Api, settings: Conf) -> None:
        self._peers: Final = peers
        self._slots: Final = slots
        self._settings: Final = settings
        self._lock: Final = threading.Lock()             # только память отказов: чтение источника — вне замка
        self._failing: Final[set[str]] = set()           # источники, чей отказ уже сказан в журнале

    def _read(self, src: str, read: Callable[[], Iterable[object]]) -> tuple[object, ...]:
        try:
            got = tuple(read())
        except Exception as e:
            with self._lock:
                first = src not in self._failing
                self._failing.add(src)
            if first:
                # шов зовут на каждом такте: отказ говорится раз на эпизод, иначе журнал тонет в повторах
                _log.warning("%s src=%s err=%s", "probe_plan_src", src, type(e).__name__)
            return ()
        with self._lock:
            self._failing.discard(src)
        return got

    def _values(self) -> list[object]:
        out: list[object] = list(self._read("ifaces", lambda: [i.subnet for i in self._peers.ifaces()]))
        for decl in _ZONE:
            out.extend(self._read(decl.key, lambda: [self._settings.get(decl)]))
        out.extend(self._read("lan_space", lambda: [self._slots.lan_space()]))
        return out

    def __call__(self) -> tuple[Net4, ...]:
        found: list[Net4] = []
        for value in self._values():
            net = _net(value)
            if net is None or not net.overlaps(PROBE_NET):
                continue
            text = Net4(str(net))
            if text not in found:
                found.append(text)
        return tuple(found)


__all__ = ["Plan"]
