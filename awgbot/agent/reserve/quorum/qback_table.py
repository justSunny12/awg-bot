"""qback_table.py — автомат `quorum_back` (кандидат своей линии в отъезде): таблица переходов, проекция строки и
сборка автомата. Правила — `qback_moves.py`; типы — `qback_model.py`.

Состояние у строки одно: ни одна строка таблицы его не меняет, и ждущие действия строки (слова `qrel`) переживают
любой следующий переход. Порядок строк таблицы — порядок выбора. Номера строк читает сторона: по ним она решает,
слать ли шлюзам «забираю».
События шага машины (`tick:quorum_back`) перебираются так: снятие шагом `Rel`; первое и повторное подтверждение;
подтверждений хватило — отказ либо событие возврату; затем строки сверки без шага. Шаг `Confirm`, которому не с чем
работать (условия решения не выполнены), строки не находит — решение машины снимает сверка стороны.
"""
from __future__ import annotations

import sqlite3
from typing import Final, Protocol, Sequence, get_args

from awgbot.agent.kernel.clock import Clock
from awgbot.agent.reserve.fsm.table import MachineSpec, Row, Transition
from awgbot.agent.reserve.fsm.views import QBackView
from awgbot.agent.reserve.quorum import qback_moves as m
from awgbot.agent.reserve.quorum.qback_model import QBACK_STATES, QBackData, QBackFacts, QBackTableEvent

KEY: Final = "quorum_back"
EVENTS: Final[tuple[str, ...]] = tuple(get_args(QBackTableEvent))
TQ: Final = "tick:quorum"
TB: Final = "tick:quorum_back"
GW_OK: Final = "gw:qtake_ok"
GW_NO: Final = "gw:qtake_no"


class QBackFactsRead(Protocol):
    def facts(self, cur: sqlite3.Cursor) -> QBackFacts:
        """Снимок фактов в транзакции перехода."""


def _t(n: str, event: str, guard: m.Guard, do: m.Do) -> Transition[object]:
    return Transition(f"{KEY}.{n}", (), event, guard, do)


TABLE: Final[Sequence[Transition[object]]] = (
    # пары нет; отъезда больше нет
    _t("B50", "unpair", m.yes, m.cleared),
    _t("B02", TQ, m.g_home, m.home),
    _t("B04", TQ, m.g_gone, m.drop),
    # шаги машины
    _t("B12", TB, m.g_rel, m.rel),
    _t("B06", TB, m.g_decide, m.decide),
    _t("B06r", TB, m.g_again, m.again),
    _t("B06x", TB, m.g_take_off, m.drop),
    _t("B06t", TB, m.g_take, m.take),
    # сверка без шага
    _t("B12r", TB, m.g_lost, m.drop),
    _t("B13", TB, m.g_failed, m.drop),
    # ответы своих шлюзов
    _t("G01", GW_OK, m.g_take_ok, m.take_ok),
    _t("G02", GW_NO, m.g_take_no, m.take_no),
)


def view(row: Row) -> QBackView:
    return QBackView(taking=m.data(row).taking)


def spec(reader: QBackFactsRead, clock: Clock) -> MachineSpec[object]:
    """Автомат `quorum_back` целиком. Факты — `reader.facts` в транзакции перехода; к ним — момент перехода."""
    state = QBACK_STATES[0]

    def facts(cur: sqlite3.Cursor) -> object:
        return m.Snap(base=reader.facts(cur), now=clock.moment())

    def initial() -> Row:
        return Row(machine=KEY, state=state, step="", episode="", epoch=0, rev=0, entered=clock.moment(), due=None,
                   tries=0, why="", data=QBackData())

    return MachineSpec(key=KEY, states=tuple(QBACK_STATES), events=EVENTS, table=TABLE, facts=facts, initial=initial,
                       data=QBackData)


__all__ = ["EVENTS", "GW_NO", "GW_OK", "KEY", "QBackFactsRead", "TABLE", "TB", "TQ", "spec", "view"]
