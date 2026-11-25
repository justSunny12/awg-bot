"""lead_turn.py — машинная часть стороны лидера кворума: сверка машины со строкой автомата, её шаг и событие такта,
срок, проба голосующего, справка ответчика.

Часть общая у сервера и у гостевого экземпляра: стороны различаются сборщиком снимка (`core`), тем, что делается после
каждой сверки (`synced`), и тем, кого спрашивают прежде принятия эпохи пробы (`asked`). Замка здесь нет: входы зовёт
сторона под своим замком входов, и события автомату идут по одному. Из сети и службы хоста — только справка ответчика
(`traffic.live`).
"""
from __future__ import annotations

import logging
from typing import Callable, Final

from awgbot.agent.kernel.clock import Clock
from awgbot.agent.reserve.fsm.engine import Engine
from awgbot.agent.reserve.fsm.table import Event
from awgbot.agent.reserve.quorum.lead_facts import Core
from awgbot.agent.reserve.quorum.lead_machine import LeadMachine
from awgbot.agent.reserve.quorum.lead_table import KEY, TL, WB
from awgbot.agent.reserve.quorum.model import EPOCH_SPAN, INFO_EVERY_S, ProbeEpoch
from awgbot.agent.traffic import api as traffic_api
from awgbot.agent.wire.quorum.probe import Probe, ProbeInfo, Reply

log = logging.getLogger("awgbot.agent.reserve")

PROBE_SYNC_S: Final = 1.0                # машины нет — сверка по пробе не чаще
TOLD_MAX: Final = 64                     # помнить отказов принятия эпохи (эпоха, причина) не больше
# коды строк журнала — первым аргументом записи
LOG_WAIT: Final = "adopt_wait"
LOG_REFUSED: Final = "adopt_refused"


def rid(rule: str) -> str:
    """Номер строки таблицы без имени автомата."""
    return rule.rsplit(".", 1)[-1]


class LeadTurn:
    def __init__(self, engine: Engine, clock: Clock, mono: Callable[[], float], machine: LeadMachine,
                 core: Callable[[], Core], *, traffic: traffic_api.Api | None = None, guest: bool = False,
                 synced: Callable[[Core, float], None] | None = None,
                 asked: Callable[[Probe], bool] | None = None) -> None:
        self._engine: Final = engine
        self._clock: Final = clock
        self._mono: Final = mono
        self._machine: Final = machine
        self._core: Final = core
        self._traffic: Final = traffic
        self._guest: Final = guest
        self._synced: Final = synced
        self._asked: Final = asked
        self._info: ProbeInfo | None = None
        self._info_at: float | None = None
        self._probe_sync_at: float | None = None
        self._refused: set[tuple[int, str]] = set()

    def sync(self) -> Core:
        """Машина — по строке и журналу; затем то, что сторона делает после каждой сверки."""
        c = self._core()
        now = self._mono()
        self._machine.sync(c, now)
        if self._synced is not None:
            self._synced(c, now)
        return c

    def lead(self) -> None:
        """Машинная часть такта: сверка, шаг и событие, сверка. Событие не прошло — исключение уходит вызывающему,
        шаг остаётся должным у машины: срок — ноль, `due` и такт повторяют событие."""
        c = self.sync()
        now = self._mono()
        body = self._machine.body(c, now, self.live(now) if self._machine.home() else None)
        if body is None:
            return
        try:
            rule = rid(self._engine.send(KEY, Event(TL, body)))
            self._machine.sent()
        finally:
            self.sync()
        if rule == "T32":
            log.info("quorum %s: кворум под принятой эпохой %d есть — жду слова второй стороны", LOG_WAIT,
                     self._machine.epoch())

    def wait_s(self) -> float | None:
        """Сколько до ближайшего срока машины лидера; ждать нечего — `None`. Должный шаг — ноль."""
        now = self._mono()
        at = self._machine.deadline(now)
        return None if at is None else max(0.0, at - now)

    def due(self) -> None:
        """Срок машины пришёл — её шаг и событие автомату; не пришёл — ничего."""
        now = self._mono()
        at = self._machine.deadline(now)
        if at is None or at > now:
            return
        self.lead()

    def probe_in(self, p: Probe) -> Reply | None:
        """Проба голосующего (разобрана и сверена с адресом источника вызывающим); ответа нет — `None`."""
        now = self._mono()
        if not self._machine.has():
            # машину может завести проба раньше первого такта; факты на каждую пробу не пересобираются
            if self._probe_sync_at is not None and now - self._probe_sync_at < PROBE_SYNC_S:
                return None
            self._probe_sync_at = now
            self.sync()
        verdict = self._machine.probe_in(p, now)
        if verdict is None or verdict == "ignore":
            return None
        if verdict == "adopt":
            if self._asked is not None and not self._asked(p):
                pass                                 # спрошенный не ответил: эпоха не принята, о сбое сказал он сам
            elif self._engine.send(KEY, Event(WB, ProbeEpoch(e=p.e, who=p.n, guest=self._guest))):
                self.sync()
            else:
                self._refusal(p)
        return self._machine.reply_for(p, now, self.live(now))

    def live(self, now: float) -> ProbeInfo | None:
        """Справка ответчика из своей памяти; свежая — не чаще `INFO_EVERY_S`, отказ — прежняя либо никакой."""
        if self._traffic is None:
            return None
        if self._info_at is None or now - self._info_at >= INFO_EVERY_S:
            self._info_at = now
            try:
                live = self._traffic.live()
            except Exception as e:                   # noqa: BLE001 — без справки проба и такт обходятся
                log.debug("quorum: справка ответчика: %s", type(e).__name__)
            else:
                self._info = ProbeInfo(hs=int(live.online), flow=bool(live.flowing), at=self._clock.moment())
        return self._info

    def _refusal(self, p: Probe) -> None:
        """Эпоха пробы не принята — строка журнала раз на (эпоха, причина)."""
        why = "far" if p.e > self._machine.epoch() + EPOCH_SPAN else "busy"
        if (p.e, why) in self._refused:
            return
        if len(self._refused) >= TOLD_MAX:
            self._refused.clear()
        self._refused.add((p.e, why))
        log.info("quorum %s: эпоха пробы %d узла %s не принята: %s", LOG_REFUSED, int(p.e), p.n, why)


__all__ = ["LOG_REFUSED", "LOG_WAIT", "LeadTurn", "PROBE_SYNC_S", "TOLD_MAX", "rid"]
