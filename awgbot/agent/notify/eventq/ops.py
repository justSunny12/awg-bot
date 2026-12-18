"""ops.py — исполнение договора модуля notify.eventq над очередью событий ядра.

Очередь (`agent/kernel/events`) — общая для всех подписчиков; модуль ничего в ней не хранит сам:
отдаёт подписчику ждущие строки и сигналы, рисует строкам терминала простую форму шаблона и
называет очереди исход доставки. Подтверждение терминала идёт тем же путём, что у других
подписчиков: строка подтверждена подписчиком `cli`, в той же транзакции — действие «после
доставки» события.

Чтения не пишут: строка, чей срок вышел, не отдаётся и не показывается ждущей, а снимает её такт
ядра. Подписчик-интерфейс ждёт повода у очереди (`wait`): событие людям выпущено, назван сигнал,
закоммичена транзакция `identity` (отметка «диалог открыт» могла открыть придержанную строку).
"""
from __future__ import annotations

import json
import time
from typing import Callable, Collection, Final

from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.events import Events, Row
from awgbot.agent.kernel.wiring import Halt
from awgbot.agent.notify.eventq import _text
from awgbot.agent.notify.eventq._held import Held
from awgbot.agent.notify.eventq._quiet import Hours, quiet
from awgbot.agent.notify.eventq.model import (AREA, CHANNEL, FORM, PAGE, Adopted, Area, Batch, Channel, Entry, Event,
                                              FieldsJson, Kind, Last, Outcome, Seq, Slot, SourceKey, State, To, Variant,
                                              Waiting)
from awgbot.proto.errors import ApiError
from awgbot.proto.events import AREAS
from awgbot.proto.types import Moment

ADMIN: Final = "admin"
CLI: Final = "cli"
TELEGRAM: Final = "telegram"
SERVER: Final = "server"
CLI_ACTOR: Final = "cli:"


def _prefix(area: str) -> str:
    if area and area not in AREAS:
        raise ApiError("failed", {"why": AREA})
    return f"evt_{area}_" if area else ""


class EventQ:
    def __init__(self, *, queue: Events, held: Held, hours: Hours, clock: Clock, actor: Callable[[], str | None],
                 texts: Callable[[], Callable[[Row], str]], monotonic: Callable[[], float] = time.monotonic,
                 halt: Halt | None = None, foreign: Collection[str] = ()) -> None:
        self._queue: Final = queue
        self._foreign: Final = frozenset(foreign)
        # простая форма строк одного ответа (в поясе показа, с именем шлюза-источника — порт раз на слот за ответ)
        self._texts: Final = texts
        self._held: Final = held
        self._hours: Final = hours
        self._clock: Final = clock
        self._actor: Final = actor
        self._mono: Final = monotonic
        # остановка процесса будит длинный опрос: он отвечает тем, что есть, и не держит выход
        self._halt: Final = halt if halt is not None else Halt()
        self._halt.on(queue.poke)

    # ── подписчик-интерфейс ──────────────────────────────────────────────────

    def wait(self, channel: Channel, timeout_s: int = 25, signal: int = 0,
             kinds: list[Kind] | None = None) -> Batch:
        self._chat(channel)
        deadline = self._mono() + max(0, int(timeout_s))
        while True:
            # номер повода — до чтения: событие, выпущенное между чтением и ожиданием, сменит его, и
            # ожидание кончится сразу, а не по сроку опроса
            since = self._queue.mark()
            batch = self._batch(channel, int(signal), tuple(kinds or ()))
            left = deadline - self._mono()
            if batch.events or batch.digests or batch.signals or left <= 0 or self._halt.is_set():
                return batch
            self._queue.wait(left, since=since)

    def _batch(self, channel: Channel, signal: int, kinds: tuple[str, ...]) -> Batch:
        rows, digests = self._queue.waiting(channel, limit=PAGE, kinds=kinds, digest=not kinds,
                                            held=self._rule(channel))
        signals = self._queue.signals(signal)[-_text.SIGNALS_MAX:]
        calm = self._hours.now()                        # окно — раз на выдачу: строки и сводки ответа согласны
        return Batch(events=tuple(_text.event(r, quiet(r.urgency, calm)) for r in rows[:PAGE]),
                     digests=tuple(_text.digest(d, quiet(d.top, calm)) for d in digests[:_text.DIGESTS_MAX]),
                     signals=tuple(_text.signal(s.n, s.name, s.fields) for s in signals))

    def waiting(self, channel: Channel) -> list[Event]:
        self._chat(channel)
        rows, _ = self._queue.waiting(channel, limit=0, digest=False, held=self._rule(channel))
        calm = self._hours.now()
        return [_text.event(r, quiet(r.urgency, calm)) for r in rows]

    def ack(self, channel: Channel, seqs: list[Seq], outcome: Outcome = "delivered") -> int:
        actor = self._actor() or ""
        if actor and ((channel == CLI) != actor.startswith(CLI_ACTOR) or channel == SERVER):
            raise ApiError("invalid", {"why": CHANNEL})     # подписчик `server` — только модуль своего процесса
        unique = list(dict.fromkeys(int(s) for s in seqs))
        if channel != CLI:
            # исход принимает очередь ядра: вышедшую по сроку строку она отвергает сама, а положение интерфейса
            # приёма не касается — строку, выданную до выключения, канал уже отправил
            return self._queue.settle(channel, unique, outcome)
        if outcome != "delivered":
            return 0                                    # терминал называет только «показано»
        mine = {r.seq for r in self._queue.pending((ADMIN,))}
        return self._queue.settle(CLI, [s for s in unique if s in mine], outcome)

    def withdraw(self, thread: str, to: To) -> int:
        return self._queue.emitter.withdraw(thread, to)

    def _chat(self, channel: Channel) -> None:
        if channel != TELEGRAM:
            raise ApiError("invalid", {"why": CHANNEL})

    def _rule(self, channel: Channel) -> Callable[[To], bool] | None:
        return self._held.rule() if channel == TELEGRAM else None

    # ── терминал ─────────────────────────────────────────────────────────────

    def recent(self, last: Last = 20, area: Area = "", before: int = 0) -> list[Entry]:
        _prefix(area)
        now = self._clock.moment()
        draw = self._texts()
        return [self._entry(r, now, draw) for r in self._queue.recent(min(int(last), PAGE), area, int(before))]

    def pending(self, area: Area = "") -> Waiting:
        prefix = _prefix(area)
        now = self._clock.moment()
        rows = [r for r in self._queue.pending((ADMIN,)) if r.kind.startswith(prefix)]
        draw = self._texts()
        return Waiting(items=tuple(self._entry(r, now, draw) for r in rows[:PAGE]), more=max(0, len(rows) - PAGE))

    # ── модулям своего процесса ──────────────────────────────────────────────

    def waiting_count(self) -> int:
        return self._queue.waiting_count(ADMIN)

    def forward(self, after: int = 0, timeout_s: int = 0) -> list[Event]:
        deadline = self._mono() + max(0, int(timeout_s))
        while True:
            since = self._queue.mark()                  # до чтения — как у `wait`
            rows = [r for r in self._queue.pending((ADMIN,)) if r.seq > after][:PAGE]
            left = deadline - self._mono()
            if rows or left <= 0 or self._halt.is_set():
                return [_text.event(r, r.urgency == "silent") for r in rows]
            if not self._queue.wait(left, since=since):
                return []                               # срок вышел без повода: строк не прибавилось

    def adopt(self, slot: Slot, key: SourceKey, kind: Kind, variant: Variant, fields: FieldsJson, age: int = 0,
              left: int | None = None, quiet: bool = False, mailed: bool = False) -> Adopted:
        try:
            data = json.loads(fields)
        except (ValueError, RecursionError):            # глубокая вложенность в пределах длины — тоже не по форме
            data = None
        if not isinstance(data, dict):
            raise ApiError("invalid", {"why": FORM})
        try:
            return self._queue.adopt(slot, key, kind, variant, data, age=age, left=left, quiet=quiet,
                                     mailed=mailed, owners=self._foreign)
        except ValueError:
            raise ApiError("invalid", {"why": FORM}) from None

    def forget(self, slot: Slot) -> int:
        try:
            return self._queue.forget(slot)
        except ValueError:
            raise ApiError("invalid", {"why": FORM}) from None

    # ── строка терминалу ─────────────────────────────────────────────────────

    def _entry(self, row: Row, now: str, draw: Callable[[Row], str]) -> Entry:
        """Моменты строки терминала — в поясе показа установки, как у письма."""
        state: State = "expired" if _lapsed(row, now) else row.state
        return Entry(seq=Seq(row.seq), at=Moment(row.at), kind=Kind(row.kind), variant=Variant(row.variant), to=row.to,
                     urgency=row.urgency, state=state, by=row.acked_by[:32], mailed=bool(row.mailed),
                     text=draw(row), slot=_text.slot(row.src))


def _lapsed(row: Row, now: str) -> bool:
    """Ждёт, а срок жизни вышел: моменты хранения одного пояса сравниваются строкой (как у очереди)."""
    return row.state == "new" and bool(row.until) and row.until <= now


__all__ = ["EventQ"]
