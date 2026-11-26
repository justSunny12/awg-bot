"""qback_side.py — сторона кандидата своей линии в отъезде: входы автомата `quorum_back`.

Входы: такт `reserve.quorum` (`tick`), оборот долгой задачи сокетов (`wait_s`, `due` — `sock_model.QBackDoor`), слова
своих шлюзов по каналу конфигурации (`gw_word`: взгляд на клон `qview{t: r}` и ответы на «забираю»), счёт для экрана
(`seen`), удаление пары (`unpaired`). Машинная часть входов — `qback_turn`, машина в памяти — `qback_machine`.

Замок входов — вход целиком, вместе с переходом автомата: события автомату идут по одному. Чтения держателя машины
(`seen` и шов `QBackMem`) замка входов не берут: их зовут из транзакции перехода и с экрана. Удаление пары замка входов
не берёт: такт в это время может ждать замка записи базы, который держит вызывающий.
"""
from __future__ import annotations

import logging
import threading
from typing import Callable, Final

from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.reserve.fsm.engine import Engine
from awgbot.agent.reserve.fsm.table import Event
from awgbot.agent.reserve.quorum.cand_needs import OwnEpochs, OwnSeenRead
from awgbot.agent.reserve.quorum.model import QuoTick
from awgbot.agent.reserve.quorum.qback_facts import QBackCore, QBackReader
from awgbot.agent.reserve.quorum.qback_machine import QBackMachine
from awgbot.agent.reserve.quorum.qback_model import QBackData, TakeReply
from awgbot.agent.reserve.quorum.qback_needs import LineSaid, OwnGw
from awgbot.agent.reserve.quorum.qback_table import GW_NO, GW_OK, KEY, TQ
from awgbot.agent.reserve.quorum.qback_turn import QBackTurn
from awgbot.agent.reserve.quorum.routes import Routes
from awgbot.agent.reserve.res.model import Seen
from awgbot.agent.wire.quorum.nodes import gateway_node
from awgbot.agent.wire.quorum.words import QTakeNo, QTakeOk, QView

log = logging.getLogger("awgbot.agent.reserve")

# код строки журнала — первым аргументом записи
LOG_STEP: Final = "qback_step_failed"


class QBackSide:
    def __init__(self, engine: Engine, kernel: Kernel, clock: Clock, mono: Callable[[], float],
                 reader: QBackReader, machine: QBackMachine, line: LineSaid, gw: OwnGw,
                 own_seen: OwnSeenRead, own: OwnEpochs) -> None:
        self._engine: Final = engine
        self._kernel: Final = kernel
        self._mono: Final = mono
        self._reader: Final = reader
        self._machine: Final = machine
        self._order: Final = threading.RLock()
        self._turn: Final = QBackTurn(engine, kernel, clock, mono, machine, self._core, line, gw, own_seen, own)

    # ── такт и оборот ────────────────────────────────────────────────────────
    def tick(self) -> None:
        """Такт `reserve.quorum`: шаги машины и сверка без шага, затем шаг такта автомата (отъезд и возврат) и
        сверка по его итогу. Сбой шага такта остального не отменяет; несостоявшееся событие машины уходит вызывающему
        после шага такта."""
        with self._order:
            try:
                self._turn.turn(settle=True)
            finally:
                try:
                    self._engine.send(KEY, Event(TQ, QuoTick("refresh")))
                except Exception as e:               # noqa: BLE001 — сбой шага не отменяет сверки
                    log.warning("%s step=%s err=%s", LOG_STEP, "refresh", type(e).__name__)
                self._turn.sync()

    def wait_s(self) -> float | None:
        """Сколько до ближайшего срока машины; ждать нечего либо машины нет — `None`."""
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

    # ── слова своих шлюзов ───────────────────────────────────────────────────
    def gw_word(self, slot: int, word: QView | QTakeOk | QTakeNo) -> bool:
        """Слово своего шлюза `slot` по каналу конфигурации; не о своей линии, взгляд не на клон либо пары нет —
        `False`."""
        with self._order:
            c = self._turn.sync()
            side = c.side if c.paired else None
            now = self._mono()
            if isinstance(word, QView):
                if not self._machine.hold.word(slot, word, now):
                    return False
                self._turn.turn()                    # слово без номера круга — повод опросить сразу
                return True
            if side is None or word.l != side:
                return False
            try:
                node = gateway_node(side, slot)
            except ValueError:
                return False
            refusal = word if isinstance(word, QTakeNo) else None
            reply = TakeReply(node=node, e=word.e, n=word.n, why=refusal.why if refusal is not None else None)
            self._engine.send(KEY, Event(GW_OK if refusal is None else GW_NO, reply))
            d = self._engine.row(KEY).data
            assert isinstance(d, QBackData)
            t = d.taking
            if t is not None and t.e == word.e:
                # номер круга сверяет машина; отказ не подтверждавшего узла строку не трогает, а машине нужен
                if refusal is None:
                    self._machine.hold.take_ok(node, word.n, now)
                else:
                    self._machine.hold.take_no(node, word.n, refusal.why, now)
            self._turn.turn()
            return True

    # ── чтения и удаление пары ───────────────────────────────────────────────
    def seen(self) -> Seen | None:
        """Сколько голосующих видят мой бот на втором сервере — счёт машины; машины нет — `None`."""
        return self._machine.seen(self._mono())

    def unpaired(self) -> None:
        """Пара удалена: машины нет, слова шлюзов и отметки памяти забыты."""
        self._machine.hold.forget()
        self._turn.forget()

    # ── внутреннее ───────────────────────────────────────────────────────────
    def _core(self) -> QBackCore:
        with self._kernel.tx() as cur:
            return self._reader.core(cur)


def qback_routes(routes: Routes, side: QBackSide) -> None:
    """Обработчики стороны в таблице слов своих шлюзов. Взгляд на клон (`qview{t: r}`) сторона лидера запоминает
    и отдаёт дальше — сюда."""
    routes.on_gw(QView, side.gw_word)
    routes.on_gw(QTakeOk, side.gw_word)
    routes.on_gw(QTakeNo, side.gw_word)


__all__ = ["LOG_STEP", "QBackSide", "qback_routes"]
