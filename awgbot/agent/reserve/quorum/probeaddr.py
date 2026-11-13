"""
probeaddr.py — часть пакета quorum (см. __init__): свой зонд к AWG второго сервера идёт за
её новым адресом.

Конфиг зонда к AWG второй стороны собирает она сама (`qprobe`) — со своим записанным
адресом. Сменила она адрес — зонд стучится на прежний, свой взгляд «не вижу» складывается с
«не вижу» её шлюзов, и кандидат забирает пользователей живого сервера. Тот же приём, что у
шлюза: адрес, с которого вторую сторону видит линк пары, подставляется в `Endpoint` зонда —
если свой взгляд уже не «вижу» (ответы пропущены), адрес свежий и не равен хосту конфига.
Ответ зонда за `PROBE_S` — подстановка держится (ответ доказывает ключами её интерфейс
пользователей); нет — зонд обратно на текст конфига, тот же адрес не раньше чем через
`RETRY_S`. Правила кворума не меняются: кандидат, который сам видит лидера при «нет» шлюзов,
ждёт долгий срок — шлюзы успевают догнать адрес.

Подстановка живёт в выборе желаемых интерфейсов зондов (а не разовым подъёмом): повтор
подъёма вернул бы текст конфига. Снимается, когда конфиг сам стал с этим адресом (вторая
сторона исправила записанный), и вместе с парой. Память — этого объекта.
"""
from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass
from typing import Callable, Final

from awgbot.common import srvaddr as rule

log = logging.getLogger("awgbot.services")

_BLIND: Final = frozenset({"sus", "uns"})         # взгляд голосующего: ответы пропущены


@dataclass
class _Sub:
    ip: str
    at: float
    kept: bool = False


class ProbeAddr:
    """Подстановка адреса в свои зонды к AWG второй стороны: по имени интерфейса зонда."""

    def __init__(self, fresh: Callable[[], str], *, mono: Callable[[], float] = time.monotonic) -> None:
        self._fresh: Final = fresh               # свежий адрес второй стороны по линку пары; пусто — не вижу
        self._mono: Final = mono
        self._lock: Final = threading.Lock()     # желаемые зонды собирают такт кворума и такт голосующего
        self._subs: dict[str, _Sub] = {}
        self._tried: dict[tuple[str, str], float] = {}

    def reset(self) -> None:
        """Пары больше нет: подстановки и счёт попыток — прочь."""
        with self._lock:
            self._subs.clear()
            self._tried.clear()

    def conf(self, name: str, conf: str, view: str) -> str:
        """Конфиг зонда `name` с подстановкой, если она стоит или пора её ставить; `view` — свой
        взгляд этого зонда (`see`, `sus`, `uns`, `new`, `held`)."""
        with self._lock:
            return self._conf(name, conf, view)

    def _conf(self, name: str, conf: str, view: str) -> str:
        now, host = self._mono(), rule.conf_host(conf)
        sub = self._subs.get(name)
        if sub is not None:
            if sub.ip == host:
                self._subs.pop(name)                      # конфиг догнал: источник снова один
                return conf
            if not sub.kept and view == "see":
                sub.kept = True
                log.info("кворум: свой зонд %s на %s отвечает — держу адрес", name, sub.ip)
            if not sub.kept and now - sub.at >= rule.PROBE_S:
                self._subs.pop(name)
                self._tried[(name, sub.ip)] = now
                log.info("кворум: свой зонд %s на %s за %d с не ответил — снова на адресе конфига",
                         name, sub.ip, rule.PROBE_S)
                return conf
            fresh = self._fresh()
            if not (sub.kept and view in _BLIND and fresh and fresh != sub.ip):
                return rule.with_host(conf, sub.ip)
            self._subs.pop(name)                          # державшийся адрес замолчал, а линк пары видит другой
        fresh = self._fresh()
        if view not in _BLIND or not fresh or fresh == host:
            return conf
        last = self._tried.get((name, fresh))
        if last is not None and now - last < rule.RETRY_S:
            return conf
        self._subs[name] = _Sub(fresh, now)
        log.info("кворум: свой зонд %s — на %s (адрес второго сервера по линку пары)", name, fresh)
        return rule.with_host(conf, fresh)
