"""sockets.py — оборот долгой задачи `reserve.quorum_sockets` стороны сервера.

Один поток на оба дела: ожидание пробы на сокете ответчика — не дольше шага `POLL_S`, ближайшего срока машины лидера и
ближайшего срока своих голосующих; затем половина своих голосующих (`VoterTurn.turn`); затем срок машины лидера —
каждым оборотом, была датаграмма или нет: лишение кворума приходит ровно в срок, не дожидаясь такта. Последним —
оборот стороны кандидата линии второй стороны (`CandDoor`, если сборка её назвала): её срок тоже укорачивает ожидание,
а смена своего взгляда, случившаяся в половине голосующих, доходит до машины кандидата тем же оборотом. За ней —
оборот стороны кандидата своей линии в отъезде (`QBackDoor`) по тем же правилам: срок, сбой, смена взгляда на клон.

Сбой шага остальные шаги оборота не отменяет и задачу не роняет. После сбойного оборота следующий ждёт на ответчике
ровно `POLL_S`: срок машины, который не удаётся исполнить, иначе дал бы горячий круг. Тот же круг без сбоя — срок
соседей, который остаётся нулевым: один нулевой оборот идёт без ожидания (срок пришёл), второй подряд и дальше ждут
`REPLY_POLL_S`, пока оборот не прождёт ненулевой срок. Строка журнала о сбое шага — раз на эпизод: до первого
удачного вызова того же шага.
"""
from __future__ import annotations

import logging
import threading
from typing import Callable, Final

from awgbot.agent.reserve.quorum.probe_peers import err
from awgbot.agent.reserve.quorum.responder import Responder
from awgbot.agent.reserve.quorum.sock_model import POLL_S, REPLY_POLL_S, CandDoor, LeadDoor, QBackDoor, VoterTurn

log = logging.getLogger("awgbot.agent.reserve")


class Sockets:
    def __init__(self, lead: LeadDoor, responder: Responder, voters: VoterTurn | None = None) -> None:
        self._lead: Final = lead
        self._responder: Final = responder
        self._voters: Final = voters
        self._cand: CandDoor | None = None
        self._qback: QBackDoor | None = None
        self._bad = False                                # прошлый оборот был сбойным
        self._zeros = 0                                  # сколько оборотов подряд срок соседей — ноль
        self._told: set[str] = set()                     # шаги, чей сбой уже назван

    def cand_by(self, door: CandDoor | None) -> None:
        """Сторона кандидата — раз после сборки, до запуска задачи; `None` — снять."""
        self._cand = door

    def qback_by(self, door: QBackDoor | None) -> None:
        """Сторона кандидата своей линии в отъезде — раз после сборки, до запуска задачи; `None` — снять."""
        self._qback = door

    def run(self, stop: threading.Event) -> None:
        """Долгая задача: обороты до остановки; на выходе сокеты закрыты, повторный запуск открывает их заново."""
        try:
            while not stop.is_set():
                self.turn(stop)
        finally:
            closers: list[Callable[[], None]] = [self._responder.close]
            if self._voters is not None:
                closers.append(self._voters.close)
            for close in closers:
                try:
                    close()
                except Exception:                        # noqa: BLE001 — второй закрывается всё равно
                    pass

    def turn(self, stop: threading.Event) -> None:
        """Один оборот: срок ожидания → ответчик → свои голосующие → срок лидера → оборот стороны кандидата → оборот
        стороны кандидата своей линии. Исключения наружу не выходят."""
        bad = False
        t = POLL_S
        if not self._bad:
            try:
                t = self._wait()
            except Exception as e:                       # noqa: BLE001
                bad = self._failed("wait", e)
                t = POLL_S
            else:
                self._told.discard("wait")
        if t > 0:
            self._zeros = 0
        else:
            self._zeros += 1
            if self._zeros > 1:
                t = REPLY_POLL_S                         # срок пришёл и не уходит: без паузы — холостой круг
        try:
            self._responder.turn(t)
        except Exception as e:                           # noqa: BLE001
            bad = self._failed("resp", e)
            stop.wait(POLL_S)                            # ожидания на сокете могло не быть
        else:
            self._told.discard("resp")
        if self._voters is not None:
            try:
                self._voters.turn()
            except Exception as e:                       # noqa: BLE001
                bad = self._failed("voter", e)
            else:
                self._told.discard("voter")
        try:
            self._lead.due()
        except Exception as e:                           # noqa: BLE001
            bad = self._failed("due", e)
        else:
            self._told.discard("due")
        cand = self._cand
        if cand is not None:
            try:
                cand.due()
            except Exception as e:                       # noqa: BLE001
                bad = self._failed("cand", e)
            else:
                self._told.discard("cand")
        qback = self._qback
        if qback is not None:
            try:
                qback.due()
            except Exception as e:                       # noqa: BLE001
                bad = self._failed("qback", e)
            else:
                self._told.discard("qback")
        self._bad = bad

    def _wait(self) -> float:
        t = POLL_S
        w = self._lead.wait_s()
        if w is not None:
            t = min(t, w)
        if self._voters is not None:
            v = self._voters.wait_s()
            if v is not None:
                t = min(t, v)
        cand = self._cand
        if cand is not None:
            c = cand.wait_s()
            if c is not None:
                t = min(t, c)
        qback = self._qback
        if qback is not None:
            q = qback.wait_s()
            if q is not None:
                t = min(t, q)
        return max(0.0, t)

    def _failed(self, step: str, e: BaseException) -> bool:
        if step not in self._told:
            self._told.add(step)
            log.warning("%s step=%s err=%s", "sock_turn", step, err(e))
        return True


__all__ = ["Sockets"]
