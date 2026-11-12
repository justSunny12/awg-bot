"""ops.py — исполнение договора модуля notify.eventq над очередью событий агента.

Очередь (`agent/kernel/events`) — общая для всех подписчиков; модуль ничего в
ней не хранит сам: читает её строки, рисует каждой простую форму шаблона и
называет очереди исход показа в терминале. Подтверждение идёт тем же путём,
что у других подписчиков: строка подтверждена подписчиком `cli`, в той же транзакции —
действие «после доставки» события, строка журнала доставки — та же
(`… → admin: доставлено (cli)`).

Срок жизни ждущих событий снимает забор интерфейса; у шлюза без интерфейса забирать
некому, поэтому строка, чей срок вышел, здесь считается снятой по сроку сразу:
ждущей её не показать и не подтвердить.
"""
from __future__ import annotations

import logging
from datetime import tzinfo
from typing import Final

from awgbot.agent.kernel.clock import STORE_TZ, Clock
from awgbot.agent.kernel.events import EXPIRED, NEW, Event, Events
from awgbot.agent.notify.eventq.model import (PAGE, TEXT_MAX, Area, Count, Entry, Role, Seq, State, Urgency,
                                              Waiting)
from awgbot.proto.errors import ApiError
from awgbot.proto.events import AREAS
from awgbot.proto.types import Moment
from awgbot.render import events as render

log = logging.getLogger("awgbot.agent.eventq")

CHANNEL: Final = "cli"
ADMIN: Final = "admin"
DEEPER: Final = 4                                 # во сколько раз шире следующая выборка, когда страница вглубь не набралась


def _prefix(area: str) -> str:
    if area and area not in AREAS:
        raise ApiError("failed", {"why": "area"})
    return f"evt_{area}_" if area else ""


class EventQ:
    def __init__(self, events: Events, *, clock: Clock) -> None:
        self._events: Final = events
        self._clock: Final = clock

    # ── договор ──────────────────────────────────────────────────────────────

    def recent(self, last: Count = 20, area: Area = "", before: int = 0) -> list[Entry]:
        _prefix(area)
        now, tz = self._clock.moment(), self._tz()
        return [self._entry(ev, now, tz) for ev in self._older(min(int(last), PAGE), area, int(before))]

    def pending(self, area: Area = "") -> Waiting:
        prefix = _prefix(area)
        now, tz = self._clock.moment(), self._tz()
        rows = [ev for ev in self._waiting(now) if ev.kind.startswith(prefix)]
        return Waiting(items=tuple(self._entry(ev, now, tz) for ev in rows[:PAGE]), more=max(0, len(rows) - PAGE))

    def ack(self, seqs: list[Seq]) -> int:
        waiting = {ev.seq for ev in self._waiting(self._clock.moment())}
        done = 0
        for seq in dict.fromkeys(int(s) for s in seqs):
            if seq in waiting and self._events.ack(CHANNEL, seq):
                done += 1
        return done

    # ── выборки ──────────────────────────────────────────────────────────────

    def _waiting(self, now: str) -> list[Event]:
        """Ждущие администратору, чей срок не вышел."""
        return [ev for ev in self._events.pending((ADMIN,)) if not _lapsed(ev, now)]

    def _older(self, last: int, area: str, before: int) -> list[Event]:
        """Последние `last` строк области с номером меньше `before`. Очередь отдаёт последние
        строки без предела по номеру: выборка шире, пока страница не набралась или строки
        не кончились."""
        if before <= 0:
            return self._events.recent(last, area)
        span = last
        while True:
            got = self._events.recent(span, area)
            older = [ev for ev in got if ev.seq < before]
            if len(older) >= last or len(got) < span:
                return older[-last:] if older else []
            span *= DEEPER

    # ── строка наружу ────────────────────────────────────────────────────────

    def _tz(self) -> tzinfo:
        """Пояс показа — пояс «сейчас» часов сборки (как у сроков подписки)."""
        return self._clock.now().tzinfo or STORE_TZ

    def _entry(self, ev: Event, now: str, tz: tzinfo) -> Entry:
        state: State = EXPIRED if _lapsed(ev, now) else _state(ev.state)
        return Entry(seq=ev.seq, at=Moment(ev.at), name=ev.name, role=_role(ev.role), pid=max(0, ev.pid),
                     urgency=_urgency(ev.urgency), state=state, by=ev.acked_by[:32], mailed=bool(ev.mailed),
                     text=_text(ev, tz)[:TEXT_MAX])


def _lapsed(ev: Event, now: str) -> bool:
    """Ждёт, а срок жизни вышел: моменты хранения одного пояса сравниваются строкой (как у очереди)."""
    return ev.state == NEW and bool(ev.until) and ev.until <= now


def _text(ev: Event, tz: tzinfo) -> str:
    """Простая форма события; без шаблона или не по каталогу — запасная строка с именем."""
    tpl = None if ev.flaw else render.find(ev.kind, ev.variant, ev.role)
    if tpl is None:
        return render.plain(render.fallback(ev.name))
    try:
        return tpl.plain(ev.fields, tz)
    except Exception as e:                            # noqa: BLE001 — слова не теряют строку
        log.error("шаблон события %s отказал: %s", ev.name, e)
        return render.plain(render.fallback(ev.name))


_ROLES: Final[dict[str, Role]] = {"admin": "admin", "peer_admin": "peer_admin", "user": "user", "holder": "holder"}
_URGENCY: Final[dict[str, Urgency]] = {"critical": "critical", "normal": "normal", "silent": "silent"}
_STATES: Final[dict[str, State]] = {"new": "new", "acked": "acked", "failed": "failed", "expired": "expired",
                                    "replaced": "replaced"}


def _role(value: str) -> Role:
    return _ROLES[value]


def _urgency(value: str) -> Urgency:
    return _URGENCY.get(value, "normal")


def _state(value: str) -> State:
    return _STATES[value]
