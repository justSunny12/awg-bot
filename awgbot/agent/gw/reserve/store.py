"""store.py — хранилище gw.reserve: пять ключей состояния `st_gw_reserve` через шов ядра (`records.py`).

Чтение-изменение-запись — транзакцией ядра с замком записи с первой строки (`tx`): такт, ответы зондов, слова резерва,
слова своего сервера и документ — разные потоки. Скрипт и сеть внутри транзакции не идут: сначала скрипт, затем
свежее чтение и запись. Чтение ничего не коммитит; то же значение не пишется (коммит будит такт снимка `gw.mon.push`).
`to_disk` — зафиксированное на диск целиком, перед словом, которое обещает другой стороне записанное: вне транзакции.
"""
from __future__ import annotations

from typing import ContextManager, Final

from awgbot.agent.gw.reserve.records import (PROGRESS, QUORUM, SECTION, TGVIA, VOTES, Progress, Quorum, Section, TgMark,
                                             Votes, dump, load)
from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.state import State
from awgbot.proto import owners

OWNER: Final = "agent.gw.reserve"
MODULE: Final = "gw.reserve"


def table_of(owner: str) -> str:
    """Таблица состояния владельца — по записи реестра владения (имя таблицы строкой — только у шва)."""
    return next(r.name for r in owners.load().of_kind("state") if r.owner == owner)


class Store:
    def __init__(self, kernel: Kernel, *, strict: bool = False, clock: Clock | None = None) -> None:
        self._kernel: Final = kernel
        self._state: Final = State(kernel, table_of(OWNER), owner=MODULE, strict=strict, clock=clock)

    def tx(self) -> ContextManager[object]:
        return self._kernel.tx(immediate=True, owner=MODULE)

    # ── чтения ───────────────────────────────────────────────────────────────
    def section(self) -> Section | None:
        return Section.of(load(self._state.get(SECTION)))

    def progress(self) -> Progress:
        return Progress.of(load(self._state.get(PROGRESS)))

    def tgvia(self) -> TgMark:
        return TgMark.of(load(self._state.get(TGVIA)))

    def quorum(self) -> Quorum | None:
        return Quorum.of(load(self._state.get(QUORUM)))

    def votes(self) -> Votes:
        return Votes.of(load(self._state.get(VOTES)))

    # ── записи (в транзакции вызывающего) ────────────────────────────────────
    def section_put(self, sec: Section) -> bool:
        return self._state.put(SECTION, dump(sec), skip_same=True)

    def progress_put(self, pr: Progress) -> bool:
        return self._state.put(PROGRESS, dump(pr), skip_same=True)

    def tgvia_put(self, mark: TgMark) -> bool:
        return self._state.put(TGVIA, dump(mark), skip_same=True)

    def quorum_put(self, q: Quorum) -> bool:
        return self._state.put(QUORUM, dump(q), skip_same=True)

    def votes_put(self, v: Votes) -> bool:
        return self._state.put(VOTES, dump(v), skip_same=True)

    def to_disk(self) -> None:
        """Всё зафиксированное — на диск (`Kernel.to_disk`): обычный коммит пропажу питания хоста не переживает, а
        слово `qtake_ok` обещает кандидату записанное. Вне транзакции и вне `tx()`; отказ — исключением."""
        self._kernel.to_disk()

    def drop(self, *keys: str) -> None:
        """Снять ключи (раздел снят): только те, что есть — пустая запись не коммитится зря."""
        for key in keys:
            if self._state.has(key):
                self._state.delete(key)


__all__ = ["MODULE", "OWNER", "Store", "table_of"]
