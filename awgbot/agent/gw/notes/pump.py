"""pump.py — отдача уведомлений шлюза серверу: что ушло в этой сессии, ответы сервера, побудка (правило — `part.py`).

Состояние — память процесса под одним замком: открыта ли обычная сессия; ушедшие в ней и ещё не отвеченные строки
(номер → момент строки: ключ повтора); строка, на которой сервер сказал «полно», и срок повтора с неё. Отправка
(`pump`) зовётся из трёх потоков — открытие сессии (поток сессии), ответ сервера (обработчик слов сессии) и поток
ожидания новых строк очереди (`loop`); исход строки называется под тем же замком, что снимает её из ушедших: строка, чей
исход ещё не записан, не уходит второй раз, и исход ей не называется дважды.
"""
from __future__ import annotations

import json
import logging
import threading
from datetime import datetime
from typing import Callable, Final

from awgbot.agent.gw.channel import api as channel_api
from awgbot.agent.gw.notes.model import FAIL_PAUSE_S, HOLD_JITTER, HOLD_S, WAIT_S, WINDOW
from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.wiring import Halt
from awgbot.agent.notify.eventq import api as eventq_api
from awgbot.agent.notify.eventq.model import Event, Outcome
from awgbot.agent.wire.gwchan import kinds
from awgbot.agent.wire.gwchan.kinds import Body, Json

log = logging.getLogger("awgbot.agent.gw.notes")

SERVER: Final = "server"                         # подписчик очереди


def word(e: Event, now: datetime, clock: Clock) -> dict[str, Json]:
    """Слово `note` строки очереди: возраст и остаток срока — от `now` по часам шлюза (сервер ставит моменты от
    приёма). Поля не по форме провода — `kinds.WordError`."""
    body: dict[str, Json] = {
        "n": int(e.seq), "at": str(e.at), "age": max(0, int((now - clock.parse(e.at)).total_seconds())),
        "kind": str(e.kind), "variant": str(e.variant), "fields": json.loads(e.fields), "quiet": bool(e.quiet)}
    if e.until is not None:
        body["left"] = max(1, int((clock.parse(e.until) - now).total_seconds()))
    return kinds.build("note", body)


class Pump:
    def __init__(self, *, eventq: eventq_api.Api, channel: channel_api.Api, clock: Clock,
                 monotonic: Callable[[], float], jitter: Callable[[float, float], float]) -> None:
        self._eventq: Final = eventq
        self._channel: Final = channel
        self._clock: Final = clock
        self._mono: Final = monotonic
        self._jitter: Final = jitter
        self._lock: Final = threading.Lock()
        self._open = False                           # обычная сессия открыта
        self._sent: dict[int, str] = {}              # ушли в этой сессии, ответа нет: номер → момент строки
        self._held: float | None = None              # «полно»: до этого момента (монотонные часы) не шлём

    # ── сессия ───────────────────────────────────────────────────────────────

    def opened(self) -> None:
        """Новая обычная сессия: всё неподтверждённое — заново с начала."""
        with self._lock:
            self._open, self._held = True, None
            self._sent.clear()
        self.pump()

    def closed(self) -> None:
        """Сессия кончилась: ответов на ушедшее больше не будет; что ушло, забудет следующее открытие."""
        with self._lock:
            self._open = False

    def answer(self, body: Body) -> None:
        """Ответ сервера `note_ack`."""
        n, at, ok, why = body.get("n"), body.get("at"), body.get("ok") is True, body.get("why")
        with self._lock:
            if not isinstance(n, int) or not self._open or self._sent.get(n) != at:
                log.debug("ответ сервера на уведомление %s (%s) — такого не отправлял", n, at)
                return
            # сервер отвечает на каждое разобранное слово по порядку прихода: ушедшие раньше без ответа он отбросил
            order = list(self._sent)                 # порядок ухода: повтор после «полно» встаёт в конец
            for early in order[:order.index(n)]:
                del self._sent[early]
                log.error("уведомление %d сервер отбросил (слово не по форме провода) — снято", early)
                self._settle(early, "failed_other")
            del self._sent[n]
            if ok:
                self._held = None
                self._settle(n, "delivered")
            elif why == "form":
                log.warning("уведомление %d сервер не принял: не по форме — снято", n)
                self._settle(n, "failed_other")
            else:
                if self._held is None:
                    log.info("уведомление %d: у сервера полно (%s) — жду", n, why or "?")
                self._held = self._mono() + self._jitter(HOLD_S * (1 - HOLD_JITTER), HOLD_S * (1 + HOLD_JITTER))
        self.pump()

    # ── отправка ─────────────────────────────────────────────────────────────

    def pump(self) -> None:
        """Ждущие строки — серверу по порядку, пока в окне есть место; «полно» держит всё до срока повтора."""
        with self._lock:
            if not self._open or (self._held is not None and self._mono() < self._held):
                return
            self._held = None
            room = WINDOW - len(self._sent)
            if room <= 0:
                return
            now = self._clock.now()
            for e in self._eventq.forward():
                if room <= 0:
                    return
                if e.seq in self._sent:
                    continue
                try:
                    body = word(e, now, self._clock)
                except kinds.WordError as err:
                    log.error("уведомление %d (%s) не укладывается в слово (%s %s) — снято", e.seq, e.kind,
                              err.why, err.field)
                    self._settle(e.seq, "failed_other")
                    continue
                if not self._channel.send("note", body):
                    return                           # сессия кончилась: новая начнёт сначала
                self._sent[e.seq] = str(e.at)
                room -= 1

    def held_s(self) -> float | None:
        """Сколько ждать срока повтора после «полно» (`None` — не ждём)."""
        with self._lock:
            return None if self._held is None or not self._open else max(0.0, self._held - self._mono())

    def _settle(self, n: int, outcome: Outcome) -> None:
        self._eventq.ack(SERVER, [n], outcome)

    # ── ожидание новых строк ─────────────────────────────────────────────────

    def loop(self, halt: Halt) -> None:
        """Ждать новых строк очереди (или срока повтора после «полно») и отдавать их — до остановки процесса
        (она будит ожидание очереди). Отказ ожидания или отправки — строка журнала и пауза `FAIL_PAUSE_S`."""
        done = threading.Event()
        halt.on(done.set)
        top = 0
        while not done.is_set():
            try:
                held = self.held_s()
                wait = WAIT_S if held is None else max(0, min(WAIT_S, int(held) + 1))
                got = self._eventq.forward(after=top, timeout_s=wait)
                if got:
                    top = max(int(e.seq) for e in got)
                due = self.held_s()
                if got or (held is not None and (due is None or due <= 0)):
                    self.pump()                      # иначе ждать снова: отправлять нечего
            except Exception:                            # noqa: BLE001 — сбой одного хода не кончает отдачу
                log.exception("уведомления серверу: ход отдачи отказал — пауза %d с", FAIL_PAUSE_S)
                done.wait(FAIL_PAUSE_S)

__all__ = ["Pump", "SERVER", "word"]
