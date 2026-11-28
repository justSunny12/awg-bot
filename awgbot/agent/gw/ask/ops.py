"""ops.py — исполнение договора gw.ask: очередь вопросов, порядок, события вопроса, приём ответа.

Значений и применения модуль не знает: какие вопросы висят и что значит ответ — у владельцев разделов (порт `Asker`,
привязка сборки). Модуль раздаёт разделы владельцам (раздел — у одного владельца: повтор — отказ сборки), собирает
висящие в порядке `ORDER`, говорит очереди событий «вопрос ждёт» и «вопрос снят» и пропускает ответ к владельцу.

Правила, на которые опираются экраны и терминал:
- чтение чистое: `questions` ничего не пишет и не снимает — потерявший смысл вопрос владелец не отдаёт, а снимает
  его такт владельца или ближайший `answer`;
- кто ответил первым (чат бота шлюза или терминал), тот и решил: ответы на вопрос раздела идут к владельцу по
  одному, второй застаёт вопрос решённым или о другом значении — `failed{why: stale}` владельца; ответы на разные
  разделы друг друга не ждут (три раздела копии настроек — один вопрос); вопроса раздела у владельцев нет — тот же
  отказ здесь, без вызова владельца;
- «вопрос снят» уходит только о вопросе, о котором очередь говорит (последняя строка нити — «ждёт»): снятие, о
  котором человеку не говорили, ни строки в чате, ни строки журнала не даёт; вопрос о копии настроек другого вида
  снимает прежний (`superseded`) тем же правилом;
- на старте процесса (`announce`) — событие о каждом висящем вопросе, о котором очередь ещё не говорит: обычный
  старт не повторяет то, что очередь уже доставила или признала недоставляемым (меню висящего вопроса заново не
  открывается); после смены бота шлюза (`again`) повторяется и доставленное — новый бот вопроса не показывал.
"""
from __future__ import annotations

import logging
import threading
from typing import Final

from awgbot.agent.gw.ask import said
from awgbot.agent.gw.ask.needs import Asker
from awgbot.agent.gw.ask.model import ORDER, STALE, Answered, CloseHow, Question, Section
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.events import Emitter
from awgbot.agent.kernel.wiring import AssemblyError, Bind
from awgbot.agent.wire.gwchan.doc import Print
from awgbot.proto.errors import ApiError
from awgbot.proto.eventq import ACKED, FAILED, NEW

log = logging.getLogger("awgbot.agent.gw.ask")

MODULE: Final = "gw.ask"
KEEP: Final[tuple[Section, ...]] = ("keep", "keep_dev", "keep_same")   # разделы одного вопроса о копии настроек


class Ask:
    def __init__(self, *, kernel: Kernel, events: Emitter, askers: Bind[tuple[Asker, ...]], queue: said.Said) -> None:
        self._kernel: Final = kernel
        self._events: Final = events
        self._askers: Final = askers
        self._queue: Final = queue
        # ответы на один вопрос — по одному (второй застаёт его решённым); замок — на раздел: ответ про аплинк,
        # идущий минуты, не держит ответ про почту
        self._guard: Final = threading.Lock()
        self._answering: dict[Section, threading.Lock] = {}

    def _lock_of(self, section: Section) -> threading.Lock:
        """Замок ответа раздела; три раздела копии настроек — один вопрос, один замок."""
        key: Section = "keep" if section in KEEP else section
        with self._guard:
            return self._answering.setdefault(key, threading.Lock())

    # ── владельцы ────────────────────────────────────────────────────────────
    def _owners(self) -> dict[Section, Asker]:
        """Раздел → владелец; раздел у двух владельцев — `AssemblyError` (ошибка сборки, не ход)."""
        out: dict[Section, Asker] = {}
        for asker in self._askers.get():
            for section in asker.sections():
                if section in out:
                    raise AssemblyError(f"раздел вопроса {section} у двух владельцев")
                out[section] = asker
        return out

    # ── договор ──────────────────────────────────────────────────────────────
    def questions(self) -> list[Question]:
        owners = self._owners()
        out: list[Question] = []
        for asker in dict.fromkeys(owners.values()):
            mine = {s for s, a in owners.items() if a is asker}
            out.extend(q for q in asker.pending() if q.section in mine)
        return sorted(out, key=lambda q: ORDER.index(q.section))

    def answer(self, section: Section, server_print: Print, accept: bool) -> Answered:
        asker = self._owners().get(section)
        if asker is None:
            raise ApiError("failed", {"why": STALE})
        with self._lock_of(section):
            return asker.answer(section, server_print, accept)

    def asked(self, section: Section) -> None:
        if section in KEEP:
            rows = said.latest(self._queue)
            for other in KEEP:
                if other != section and said.spoken(rows, other) is not None:
                    self._closed(other, "superseded")
        self._events.emit(said.PENDING, "", {"section": section})

    def closed(self, section: Section, how: CloseHow) -> None:
        if said.spoken(said.latest(self._queue), section) is not None:
            self._closed(section, how)

    def announce(self, again: bool = False) -> list[Section]:
        # сначала читать (владельцы ходят к хосту), потом писать: пустая транзакция записи будила бы чужие такты
        hanging = [q.section for q in self.questions()]
        if not hanging:
            return []
        quiet = (NEW,) if again else (NEW, ACKED, FAILED)
        out: list[Section] = []
        with self._kernel.tx(immediate=True, owner=MODULE):
            rows = said.latest(self._queue)
            for section in hanging:
                row = said.spoken(rows, section)
                if row is not None and row.state in quiet:
                    continue
                self.asked(section)
                out.append(section)
        if out:
            log.info("gw.ask: на старте — вопросы %s ждут ответа на шлюзе%s", ", ".join(out),
                     " (новый бот шлюза)" if again else "")
        return out

    def _closed(self, section: Section, how: CloseHow) -> None:
        self._events.emit(said.CLOSED, "", {"section": section, "how": how})


__all__ = ["Ask", "KEEP", "MODULE"]
