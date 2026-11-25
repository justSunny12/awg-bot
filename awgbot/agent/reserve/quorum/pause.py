"""pause.py — плановая пауза лидера перед перезапуском службы: слово `qpause` второму серверу и своим шлюзам.

Пауза — не отказ: голосующие и вторая сторона до срока не считают молчание лидера пропуском. Длина — не больше цифры
лидера `pause_seconds`. Слово уходит один раз и не копится: второй сервер без сессии его теряет, шлюз не на связи
получит остаток паузы при открытии своей сессии (`opened`). Снятие — то же слово с `dur: 0`; лишнее снятие безвредно.

Память процесса — идущая пауза: линия, срок по монотонным часам, момент `until`. Она ставится до отправки: сессия
шлюза, открывшаяся посреди рассылки, слово уже получит. Исключения из `pause` и `cancel` не выходят — их зовут перед
перезапуском службы, и он не должен сорваться на слове. Базы тело не трогает; под замком памяти соседей и журнала нет.
"""
from __future__ import annotations

import logging
import math
import threading
from typing import Callable, Mapping, cast

from awgbot.agent.kernel.clock import Clock
from awgbot.agent.reserve.quorum.probe_peers import err
from awgbot.agent.reserve.quorum.serve_model import LeadReads
from awgbot.agent.reserve.session.api import Session
from awgbot.agent.slots import api as slots_api
from awgbot.agent.slots.model import SlotId
from awgbot.agent.wire.gwchan.kinds import Json, Kind
from awgbot.agent.wire.pair.st import StQuo
from awgbot.agent.wire.quorum import words
from awgbot.agent.wire.quorum.nodes import Side, is_server, parse_node
from awgbot.agent.wire.quorum.words import QPause
from awgbot.proto.types import Moment

log = logging.getLogger("awgbot.agent.reserve")

_Going = tuple[Side, float, Moment]      # линия, срок по монотонным часам, момент `until`


class Pause:
    def __init__(self, lead: LeadReads, session: Session, slots: slots_api.Api, clock: Clock,
                 mono: Callable[[], float]) -> None:
        self._lead = lead
        self._session = session
        self._slots = slots
        self._clock = clock
        self._mono = mono
        self._lock = threading.Lock()
        self._going: _Going | None = None

    # ── входы ────────────────────────────────────────────────────────────────
    def pause(self, seconds: int) -> None:
        """Пауза на `seconds` секунд (не дольше цифры лидера); пары нет или кворум выключен — ничего."""
        try:
            st = self._lead.st_part()
            if st is None or not st.active:
                return
            dur = min(max(int(seconds), 0), int(st.tm.pause_seconds))
            if dur == 0:
                self._lift(st)
                return
            until = self._clock.after(dur)
            due = self._mono() + dur
            with self._lock:
                self._going = (st.l, due, until)
            self._send(st, QPause(l=st.l, until=until, dur=dur))
        except Exception as e:
            log.warning("%s err=%s", "qpause_failed", err(e))

    def cancel(self) -> None:
        """Пауза снята: `qpause{dur: 0}` тем же адресатам — и когда паузы не было."""
        try:
            with self._lock:
                self._going = None
            st = self._lead.st_part()
            if st is None or not st.active:
                return
            self._lift(st)
        except Exception as e:
            log.warning("%s err=%s", "qpause_failed", err(e))

    def opened(self) -> tuple[tuple[Kind, Mapping[str, Json]], ...]:
        """Ответные слова открывшейся сессии шлюза: остаток идущей паузы. Соседей не зовёт."""
        with self._lock:
            going = self._going
        if going is None:
            return ()
        line, due, until = going
        left = due - self._mono()
        if left <= 0:
            with self._lock:
                if self._going is going:
                    self._going = None
            return ()
        # часы сторон могут расходиться: шлюзу важен остаток секундами, момент — прежний
        return (("qpause", _body(QPause(l=line, until=until, dur=int(math.ceil(left))))),)

    def forget(self) -> None:
        with self._lock:
            self._going = None

    # ── рассылка ─────────────────────────────────────────────────────────────
    def _lift(self, st: StQuo) -> None:
        with self._lock:
            self._going = None
        self._send(st, QPause(l=st.l, until=self._clock.moment(), dur=0))

    def _send(self, st: StQuo, word: QPause) -> None:
        peer = False
        try:
            peer = bool(self._session.say(word))
        except Exception as e:
            log.warning("%s err=%s", "qpause_say", err(e))
        body = _body(word)
        told = 0
        for node in st.members:
            if is_server(node):
                continue
            try:
                # узел состава не по форме — сбой одного адресата: остальным слово уходит
                if self._slots.say(SlotId(parse_node(node)[1]), "qpause", body):
                    told += 1
            except Exception as e:
                log.warning("%s node=%s err=%s", "qpause_gw", node, err(e))
        log.info("%s dur=%s peer=%s gw=%s", "qpause_out", word.dur, int(peer), told)


def _body(word: QPause) -> dict[str, Json]:
    return cast("dict[str, Json]", words.encode(word))


__all__ = ["Pause"]
