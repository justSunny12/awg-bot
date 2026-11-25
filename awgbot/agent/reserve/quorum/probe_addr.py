"""probe_addr.py — свой зонд к ответчику второго сервера идёт за её новым адресом.

Параметры своего зонда собирает вторая сторона — со своим записанным адресом. Сменила она адрес — зонд стучится на
прежний, свой взгляд «не вижу» складывается с «не вижу» её шлюзов, и кандидат забирает пользователей живого сервера.
Поэтому адрес, с которого вторую сторону видит линк пары, подставляется в конечную точку зонда — если свой взгляд уже
не «вижу», адрес есть, годен и не равен записанному. Ответ зонда за `PROBE_S` — подстановка держится (ответ доказывает
ключами её интерфейс); нет — зонд обратно на записанный адрес, тот же адрес не раньше чем через `RETRY_S`.

Подстановка живёт в выборе желаемых интерфейсов зондов, а не разовым подъёмом: повтор подъёма вернул бы записанный
адрес. Снимается, когда записанный адрес стал тем же, и вместе с парой. Память — этого объекта.
"""
from __future__ import annotations

import logging
import threading
from dataclasses import dataclass
from typing import Callable, Final

from awgbot.agent.wire.quorum.probe import View
from awgbot.common import srvaddr
from awgbot.proto.types import Addr4, IfName

log = logging.getLogger("awgbot.agent.reserve")

_BLIND: Final = frozenset({"sus", "uns"})                # взгляд голосующего: ответы пропущены
_LINE: Final = "%s iface=%s addr=%s"


@dataclass
class _Sub:
    ip: str
    at: float
    kept: bool = False


class ProbeAddr:
    """Подстановка адреса второй стороны в конечные точки своих зондов — по имени интерфейса зонда."""

    def __init__(self, fresh: Callable[[], Addr4 | None], mono: Callable[[], float]) -> None:
        self._fresh: Final = fresh
        self._mono: Final = mono
        self._lock: Final = threading.Lock()             # желаемые зонды собирают разные такты
        self._subs: dict[str, _Sub] = {}
        self._tried: dict[tuple[str, str], float] = {}

    def reset(self) -> None:
        """Пары нет: подстановки и отметки попыток — прочь."""
        with self._lock:
            self._subs.clear()
            self._tried.clear()

    def endpoint(self, name: IfName, endpoint: str, view: View) -> str:
        """Конечная точка `хост:порт` зонда `name` с подстановкой, если она стоит или пора её ставить; `view` —
        свой взгляд этого зонда."""
        host, port = srvaddr.split(endpoint)
        if not host:
            return endpoint
        with self._lock:
            ip = self._pick(str(name), host, view)
        return endpoint if ip is None else f"{ip}:{port}"

    def _seen(self) -> str | None:
        try:
            fresh = self._fresh()
        except Exception:
            return None
        return str(fresh) if fresh else None

    def _pick(self, name: str, host: str, view: View) -> str | None:
        """Адрес подстановки; `None` — записанный."""
        now, blind = self._mono(), view in _BLIND
        sub = self._subs.get(name)
        if sub is not None:
            if sub.ip == host:
                del self._subs[name]                     # записанный адрес догнал: источник снова один
                return None
            if not sub.kept and view == "see":
                sub.kept = True
                log.info(_LINE, "probe_addr_keep", name, sub.ip)
            if not sub.kept and now - sub.at >= srvaddr.PROBE_S:
                del self._subs[name]
                self._mark(name, sub.ip, now)
                log.info(_LINE, "probe_addr_back", name, sub.ip)
                return None
            if not (sub.kept and blind):
                return sub.ip
            fresh = self._seen()
            if fresh is None or fresh == sub.ip:
                return sub.ip
            del self._subs[name]                         # державшийся адрес замолчал, а линк пары видит другой
        elif not blind:
            return None
        else:
            fresh = self._seen()
        if fresh is None or fresh == host or not srvaddr.unicast(fresh):
            return None
        last = self._tried.get((name, fresh))
        if last is not None and now - last < srvaddr.RETRY_S:
            return None
        self._subs[name] = _Sub(fresh, now)
        log.info(_LINE, "probe_addr_try", name, fresh)
        return fresh

    def _mark(self, name: str, ip: str, now: float) -> None:
        # отметка старше срока повтора ничего не решает: без чистки память росла бы с каждым новым адресом
        for key in [k for k, at in self._tried.items() if now - at >= srvaddr.RETRY_S]:
            del self._tried[key]
        self._tried[(name, ip)] = now


__all__ = ["ProbeAddr"]
