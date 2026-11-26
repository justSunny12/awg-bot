"""qback_needs.py — швы стороны кандидата своей линии в отъезде (`quorum_back`). Швы своего голосующего — те же, что
у кандидата линии второй стороны: `cand_needs.OwnSeenRead`, `cand_needs.OwnEpochs` (интерфейс зонда —
`probe_iface(side, "r")`; `pause` и `restart` здесь не зовутся).
"""
from __future__ import annotations

from typing import Protocol

from awgbot.agent.wire.pair.guest import GwWord
from awgbot.agent.wire.pair.st import StQuo
from awgbot.agent.wire.quorum.members import MembersForm


class LineSaid(Protocol):
    """Что этот сервер говорит о своей линии — исполняет сторона лидера (`lead_side.LeadSide`). Каждое чтение
    открывает свою транзакцию чтения и замка входов стороны лидера не берёт: из-под замка памяти не звать."""

    def st_part(self) -> StQuo | None:
        """Раздел `quo` своего `st`: линия, поколение и узлы действующего состава (нет его — узлов нет), включён ли
        кворум (`active`), порт и цифры. По этому же слову считает клон: хозяин гостя собирает ему состав из него.
        Пары нет — `None`."""

    def proposed(self) -> MembersForm | None:
        """Предложенный состав своей линии; пока его поколение больше действующего, счёт идёт по обоим."""

    def away(self) -> bool:
        """Отъезд: мои пользователи у второго сервера (`LeadFacts.q2`) — только тогда стоит свой интерфейс зонда к
        клону и нужна машина кандидата своей линии."""


class QBackMem(Protocol):
    """Память стороны кандидата своей линии — читателю фактов `quorum_back` (исполняет держатель машины). Зовётся из
    транзакции перехода: только свой листовой замок."""

    def exists(self) -> bool:
        """Машина кандидата своей линии есть в памяти процесса."""


class OwnGw(Protocol):
    """Канал конфигурации своих шлюзов — словам кворума о клоне (исполняет прокси сборки над `slots.channel_alive` и
    `slots.say` с `wire.quorum.words.encode`). Оба входа ходят в службу слотов: из-под замка памяти и из транзакции
    не звать."""

    def alive(self, slot: int) -> bool:
        """Сессия канала слота открыта."""

    def say(self, slot: int, word: GwWord) -> bool:
        """Слово `qask`, `qtake` своему шлюзу; `False` — шлюз не на связи (очереди нет, повторит круг машины)."""


__all__ = ["LineSaid", "OwnGw", "QBackMem"]
