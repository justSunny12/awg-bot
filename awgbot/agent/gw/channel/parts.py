"""parts.py — части канала: какое слово сервера кому, какие слова мимо очереди обработки.

Части (`api.Part`) отдаёт сборка роли кортежем в порядке слоёв (часть переходного пакета — последней); канал берёт
их при каждой новой сессии. Одно слово — одна часть: слово, названное двумя частями, слово самого канала (`role`,
`need_release`, `ask`, `rst_done`) или слово стороны шлюза в перечне части — ошибка сборки (`AssemblyError`), а не
выбор «кто первый».
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Final, Mapping

from awgbot.agent.gw.channel.api import Handler, Part
from awgbot.agent.kernel.wiring import AssemblyError
from awgbot.agent.wire.gwchan import kinds
from awgbot.agent.wire.gwchan.kinds import Kind

OWN: Final[frozenset[Kind]] = frozenset({"role", "need_release", "ask", "rst_done"})   # слова сервера — самому каналу


@dataclass(frozen=True)
class Table:
    parts: tuple[Part, ...]
    handlers: Mapping[Kind, Handler]
    urgent: frozenset[Kind]


def table(parts: tuple[Part, ...]) -> Table:
    handlers: dict[Kind, Handler] = {}
    urgent: set[Kind] = set()
    for part in parts:
        words = part.words()
        for kind, handler in words.items():
            word = kinds.WORDS.get(kind)
            if word is None or word.side != "server":
                raise AssemblyError(f"часть {part.name()} назвала слово {kind}, которого сервер не шлёт")
            if kind in OWN or kind in handlers:
                raise AssemblyError(f"слово канала {kind} назвали две части (вторая — {part.name()})")
            handlers[kind] = handler
        urgent |= set(part.urgent()) & set(words)
    return Table(parts=tuple(parts), handlers=handlers, urgent=frozenset(urgent))


__all__ = ["OWN", "Table", "table"]
