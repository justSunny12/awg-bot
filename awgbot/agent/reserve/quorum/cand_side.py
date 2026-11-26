"""cand_side.py — сторона кандидата кворума у сервера: входы автомата `quorum_cand` о линии второй стороны.

Входы: такт `reserve.quorum` (`tick`), оборот долгой задачи сокетов (`wait_s`, `due` — `sock_model.CandDoor`), слова
канала пары о её линии (`pair_word`: её состав `qmem` и слово её лидера `qstate{holder: peer}`), отказ её лидера на
просьбу (`ask_no`), слова шлюзов её основы по гостевому каналу (`guest_word`: взгляд `qview`, ответы на «забираю» и
точка ключа кворума `qshare`), её слово о плановой паузе (`pause_word`), удаление пары (`unpaired`). Машинная часть
входов — `cand_turn`, машина в памяти — `cand_machine`, память точек и запуск открытия по ним — `cand_exec`.

Замок входов — вход целиком, вместе с переходом автомата: события автомату идут по одному. Чтения шва `CandMem` и
отметку удержания исполняет держатель машины под своим замком: их зовут из транзакции перехода и из-под замка входов
голосующих. Порядок замков: входы стороны, входы своих голосующих, машина. Удаление пары замка входов не берёт: такт в
это время может ждать замка записи базы, который держит вызывающий.

Ответы второй стороне не обгоняют диск: `qmem_ok` идёт, когда состав с названным поколением лежит в строке и строка на
диске; ответ её лидеру `qstate` — когда отметка эпохи её линии на диске и свой голосующий не ниже неё.
"""
from __future__ import annotations

import logging
import threading
from typing import Callable, Final

from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.reserve.fsm.engine import Engine
from awgbot.agent.reserve.fsm.table import Event
from awgbot.agent.reserve.quorum.cand_blind import OwnEye
from awgbot.agent.reserve.quorum.cand_exec import CandExec
from awgbot.agent.reserve.quorum.cand_facts import CandCore, CandReader
from awgbot.agent.reserve.quorum.cand_machine import CandMachine
from awgbot.agent.reserve.quorum.cand_model import CandData, TakeReply
from awgbot.agent.reserve.quorum.cand_needs import OwnEpochs
from awgbot.agent.reserve.quorum.cand_table import KEY, NO, TQ, WP
from awgbot.agent.reserve.quorum.cand_turn import CandTurn
from awgbot.agent.reserve.quorum.lead_turn import rid
from awgbot.agent.reserve.quorum.model import QuoStep, QuoTick
from awgbot.agent.reserve.quorum.probe_model import probe_iface
from awgbot.agent.reserve.session.api import GuestLink, Session
from awgbot.agent.wire.pair.words import AskNo
from awgbot.agent.wire.quorum.nodes import Side, gateway_node
from awgbot.agent.wire.quorum.words import (QMem, QMemOk, QPause, QShare, QState, QTakeNo, QTakeOk, QView,
                                            pause_seconds)

log = logging.getLogger("awgbot.agent.reserve")

STEPS: Final[tuple[QuoStep, ...]] = ("refresh", "code_link_watch")
GW_OK: Final = "gw:qtake_ok"
GW_NO: Final = "gw:qtake_no"
# код строки журнала — первым аргументом записи
LOG_STEP: Final = "qcand_step_failed"


class CandSide:
    def __init__(self, engine: Engine, kernel: Kernel, session: Session, guest: GuestLink, clock: Clock,
                 mono: Callable[[], float], reader: CandReader, machine: CandMachine, eye: OwnEye,
                 own: OwnEpochs, opener: CandExec) -> None:
        self._engine: Final = engine
        self._kernel: Final = kernel
        self._session: Final = session
        self._clock: Final = clock
        self._mono: Final = mono
        self._reader: Final = reader
        self._machine: Final = machine
        self._own: Final = own
        self._opener: Final = opener
        self._order: Final = threading.RLock()
        self._turn: Final = CandTurn(engine, kernel, clock, mono, machine, self._core, eye, guest, own)

    # ── такт и оборот ────────────────────────────────────────────────────────
    def tick(self) -> None:
        """Такт `reserve.quorum`: шаги машины и сверка без шага, затем шаги такта автомата и запуск открытия по
        точкам — за такт свой взгляд мог стать «не вижу», и своя точка вошла в счёт. Сбой шага такта и запуска
        остальных не отменяет; несостоявшееся событие машины уходит вызывающему после шагов такта."""
        with self._order:
            try:
                self._turn.turn(settle=True)
            finally:
                for step in STEPS:
                    try:
                        self._engine.send(KEY, Event(TQ, QuoTick(step)))
                    except Exception as e:           # noqa: BLE001 — сбой шага не отменяет остальных
                        log.warning("%s step=%s err=%s", LOG_STEP, step, type(e).__name__)
                try:
                    self._opener.launch(self._turn.sync())
                except Exception as e:               # noqa: BLE001 — точки целы: запуск повторит следующий такт
                    log.warning("%s step=%s err=%s", LOG_STEP, "launch", type(e).__name__)
                self._turn.sync()

    def wait_s(self) -> float | None:
        """Сколько до ближайшего срока машины кандидата; ждать нечего либо машины нет — `None`."""
        return self._turn.wait_s()

    def due(self) -> None:
        """Оборот: сверка — каждый раз, шаги машины — по её сроку. Входа другого потока не ждёт: замок входов занят —
        ничего не сделано, сверку и шаги сделает его держатель либо следующий оборот."""
        # держатель замка входов ходит наружу (канал шлюза, гостевой канал, база): ждать его здесь — остановить
        # ответчик проб и срок машины лидера, которые идут тем же оборотом долгой задачи
        if not self._order.acquire(blocking=False):
            return
        try:
            self._turn.turn()
        finally:
            self._order.release()

    # ── слова канала пары ────────────────────────────────────────────────────
    def pair_word(self, word: QMem | QState) -> bool:
        """Слово второй стороны о её линии; пары нет, слово не о её линии либо `qstate{holder: self}` — `False`,
        и автомату оно не идёт."""
        with self._order:
            side = self._side(self._turn.sync())
            if side is None or word.l != side:
                return False
            if isinstance(word, QState):
                if word.holder != "peer":
                    return False
                self._qstate(side, word)
            else:
                self._qmem(side, word)
            self._turn.turn()                        # ансамбли могли смениться: срок машины мог прийти
            return True

    def _qmem(self, side: Side, word: QMem) -> None:
        if rid(self._engine.send(KEY, Event(WP, word))) == "T01":
            self._turn.written()
        d = self._data()
        # повтор того же слова строку не трогает, а ответ нужен: прошлый мог не дойти либо диск тогда отказал
        held = any(form is not None and form.g == word.g for form in (d.peer_next, d.peer))
        if held and self._turn.flush():
            self._session.say(QMemOk(l=side, g=word.g))

    def _qstate(self, side: Side, word: QState) -> None:
        if rid(self._engine.send(KEY, Event(WP, word))) != "Q01":
            return                                   # решение, обязательства либо приём: эпоху ей не возвращаю
        self._turn.written()
        if not self._turn.flush():
            return
        line_e = int(self._data().line_e)
        # голосующего нет — слово всё равно идёт: отметка на диске, поднимет его сверка
        self._own.epoch_in(probe_iface(side, "h"), line_e)
        self._session.say(QState(l=side, e=line_e, holder="peer", r="follower"))

    def ask_no(self, word: AskNo) -> None:
        """Её лидер отказал просьбе."""
        with self._order:
            try:
                self._engine.send(KEY, Event(NO, word))
            finally:
                self._turn.sync()

    def pause_word(self, word: QPause) -> bool:
        """Её слово о плановой паузе — своему голосующему о её сервере: столько секунд её молчание отказом не
        считается. Пары нет либо слово не о её линии — `False`. Голосующего нет — слово всё равно моё. Автомату
        оно не идёт."""
        with self._order:
            side = self._side(self._core())
            if side is None or word.l != side:
                return False
            # часы сторон могут расходиться: срок — по её `dur`, а по `until` своими часами — только без него
            seconds = pause_seconds(int(word.dur), word.until, self._clock.now(), self._clock.parse)
            self._own.pause(side, seconds)
            return True

    # ── слова шлюзов её основы ───────────────────────────────────────────────
    def guest_word(self, slot: int, word: QView | QTakeOk | QTakeNo | QShare) -> bool:
        """Слово шлюза основы `slot` по гостевому каналу; не о её линии либо пары нет — `False`. Точка не по форме
        — тоже моя: дальше её нести некому."""
        with self._order:
            side = self._side(self._turn.sync())
            now = self._mono()
            if isinstance(word, QView):
                if not self._machine.hold.word(slot, word, now):
                    return False
                self._turn.turn()                    # слово без номера круга — повод опросить сразу
                return True
            if side is None or word.l != side:
                return False
            if isinstance(word, QShare):
                # машине слово не идёт: её счёт точка не меняет — хватит сверки
                self._opener.share(slot, word)
                self._opener.launch(self._turn.sync())
                self._turn.sync()
                return True
            try:
                node = gateway_node(side, slot)
            except ValueError:
                return False
            refusal = word if isinstance(word, QTakeNo) else None
            reply = TakeReply(node=node, e=word.e, n=word.n, why=refusal.why if refusal is not None else None)
            self._engine.send(KEY, Event(GW_OK if refusal is None else GW_NO, reply))
            t = self._data().taking
            if t is not None and t.e == word.e:
                # номер круга сверяет машина; отказ не подтверждавшего узла строку не трогает, а машине нужен
                if refusal is None:
                    self._machine.hold.take_ok(node, word.n, now)
                else:
                    self._machine.hold.take_no(node, word.n, refusal.why, now)
            self._turn.turn()
            return True

    def unpaired(self) -> None:
        """Пара удалена: машины нет, слова шлюзов, их точки и отметки памяти забыты."""
        self._machine.hold.forget()
        self._turn.forget()
        self._opener.forget()

    # ── внутреннее ───────────────────────────────────────────────────────────
    def _core(self) -> CandCore:
        with self._kernel.tx() as cur:
            return self._reader.core(cur)

    def _data(self) -> CandData:
        d = self._engine.row(KEY).data
        assert isinstance(d, CandData)
        return d

    @staticmethod
    def _side(c: CandCore) -> Side | None:
        return c.side if c.paired else None


__all__ = ["CandSide", "GW_NO", "GW_OK", "LOG_STEP", "STEPS"]
