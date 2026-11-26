"""qback_facts.py — читатель фактов автомата `quorum_back`: снимок правилам таблицы (`facts`) и снимок стороне
(`core`), оба — в транзакции вызывающего.

Чужих строк автоматов и чужих данных читатель не читает: соседи — только проекциями (`out`, `back`, эпоха своего
журнала), своя строка — данные решения. Своя линия — по строке пары. Состава линии и причин «кворум выключен» здесь
нет: по ним живёт машина в памяти, а правилам хватает того, есть ли она.

Снимок стороне не спрашивает ни своего голосующего, ни память машины: сторона читает их сама, вне транзакции.
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from typing import Callable, Final

from awgbot.agent.reserve.fsm.engine import Engine
from awgbot.agent.reserve.fsm.views import BackView, JrnView, OutView
from awgbot.agent.reserve.quorum.cand_needs import OwnSeenRead
from awgbot.agent.reserve.quorum.probe_model import probe_iface
from awgbot.agent.reserve.quorum.qback_model import QBackData, QBackFacts
from awgbot.agent.reserve.quorum.qback_needs import QBackMem
from awgbot.agent.reserve.quorum.qback_table import KEY
from awgbot.agent.wire.quorum.nodes import Side


@dataclass(frozen=True)
class QBackCore:
    """Снимок стороне: данные своей строки, пара и своя линия, проекции отъезда и возврата, эпоха своего журнала
    (известная эпоха своей линии)."""
    d: QBackData
    paired: bool
    side: Side | None
    out: OutView
    back: BackView
    jrn_e: int


class QBackReader:
    def __init__(self, engine: Engine, side: Callable[[sqlite3.Cursor | None], Side | None], *,
                 own: OwnSeenRead, mem: QBackMem) -> None:
        self._engine: Final = engine
        self._side: Final = side
        self._own: Final = own
        self._mem: Final = mem

    def core(self, cur: sqlite3.Cursor) -> QBackCore:
        view = self._engine.view
        d = self._engine.row(KEY, cur=cur).data
        assert isinstance(d, QBackData)
        side = self._side(cur)
        return QBackCore(d=d, paired=side is not None, side=side, out=view(OutView, cur=cur),
                         back=view(BackView, cur=cur), jrn_e=int(view(JrnView, cur=cur).epoch))

    def facts(self, cur: sqlite3.Cursor) -> QBackFacts:
        c = self.core(cur)
        seen = self._own(probe_iface(c.side, "r")) if c.side is not None else None
        return QBackFacts(paired=c.paired, side=c.side, out=c.out.state, back=c.back.state,
                          own_e=int(seen.epoch) if seen is not None else None, exists=self._mem.exists())


__all__ = ["QBackCore", "QBackReader"]
