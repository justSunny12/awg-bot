"""table.py — автомат `session`: таблица переходов, снимок фактов, начальная строка, проекция `SessionView`.

Чистые функции над строкой, событием и снимком фактов; часов, сети и базы внутри нет (момент «сейчас», имя второго
сервера, шлюзы своей линии и какие соседи зарегистрированы — в снимке фактов, его собирает сборщик в транзакции
перехода). Строки — номера целевой таблицы; сверх неё — `session.T10` (сессия закрыта словом `need_release`: пара
ждёт, не рвётся) и `session.T11` (отметки адреса второй стороны и «где меня видят» — состояние, а не память процесса;
пишет их только переход). Удаление пары (целевая `session.T09`) — событие движка `unpair`.

События соседям — той же транзакцией и только зарегистрированным автоматам (стенд без них переходы не теряет):
`pair` — `session:opened`, `session:closed`, у сессии сопряжения — `word:need_release`; `out` — `session:down`;
`out`, `back`, `in` — `session:peer_st` (тело — `St`).
"""
from __future__ import annotations

import ipaddress
import sqlite3
from dataclasses import dataclass, replace
from typing import Callable, Final, Sequence, get_args

from awgbot.agent.reserve.fsm.engine import Engine
from awgbot.agent.reserve.fsm.table import Emit, Event, MachineKey, MachineSpec, Next, Row, Send, Transition
from awgbot.agent.reserve.fsm.views import PairView, SessionView
from awgbot.agent.reserve.pair.api import Pairing
from awgbot.agent.reserve.pair.model import LineSeen
from awgbot.agent.reserve.pair.store.api import PairStore
from awgbot.agent.reserve.session._ctx import log
from awgbot.agent.reserve.session.api import StParts
from awgbot.agent.reserve.session.model import (SESSION_STATES, GwLinks, LineApart, Liveness, Opened, SeenEp,
                                                SelfSeen, SessionData, SessionFacts, SessionTableEvent)
from awgbot.agent.kernel.clock import Clock
from awgbot.agent.slots.api import Api as SlotsApi
from awgbot.agent.wire.pair.st import St
from awgbot.proto.types import Addr4, Moment

KEY: Final = "session"
EV_MARKS: Final = "tick:marks"
EVENTS: Final[tuple[str, ...]] = tuple(get_args(SessionTableEvent)) + (EV_MARKS,)


@dataclass(frozen=True)
class Marks:
    """Тело `tick:marks`: адрес второй стороны (`seen_ep`), о каком её адресе сказано (`ep_told`), где меня видят
    (`self_seen`) — целиком, как их решил сеанс в своей транзакции."""
    seen_ep: SeenEp | None
    ep_told: Addr4 | None
    self_seen: SelfSeen | None


@dataclass(frozen=True)
class GwSeen:
    """Шлюз своей линии в снимке фактов: слот, имя, с какого момента не видит зону второго сервера (по снимку)."""
    slot: int
    name: str
    since: str


@dataclass(frozen=True)
class Facts:
    base: SessionFacts
    now: Moment
    peer: str
    near: frozenset[str]
    gws: tuple[GwSeen, ...] | None         # `None` — шлюзы не прочитались: отметки «не видит» не трогаются


def _fx(f: object) -> Facts:
    assert isinstance(f, Facts)
    return f


def _data(row: Row) -> SessionData:
    assert isinstance(row.data, SessionData)
    return row.data


def _to(row: Row, state: str, data: SessionData) -> Row:
    return replace(row, state=state, data=data)


def _send(fx: Facts, machine: MachineKey, kind: str, body: object = None) -> tuple[Send, ...]:
    return (Send(machine, Event(kind, body)),) if machine in fx.near else ()


# ── строки ───────────────────────────────────────────────────────────────────
def _opened(row: Row, ev: Event, f: object) -> Next:
    fx, d = _fx(f), _data(row)
    body = ev.body
    assert isinstance(body, Opened)
    new = replace(d, peer_version=body.version, peer_line=body.line, line_peer="", closed_release=None)
    return Next(row=_to(row, "up", new), sends=_send(fx, "pair", "session:opened"))


def _closed(row: Row, ev: Event, f: object) -> Next:
    return Next(row=_to(row, "down", _data(row)), sends=_send(_fx(f), "pair", "session:closed"))


def _reset(row: Row, ev: Event, f: object) -> Next:
    return Next(row=_to(row, "down", replace(_data(row), stale=True)))


def _step_is(step: str) -> Callable[[Row, Event, object], bool]:
    def guard(row: Row, ev: Event, f: object) -> bool:
        body, d = ev.body, _data(row)
        if not isinstance(body, Liveness) or body.step != step:
            return False
        if step == "down":
            return _fx(f).base.paired and not d.line_peer and d.down_since is None
        return d.down_since is not None
    return guard


def _down(row: Row, ev: Event, f: object) -> Next:
    fx = _fx(f)
    new = replace(_data(row), down_since=fx.now, stale=True)
    return Next(row=_to(row, row.state, new),
                emits=(Emit("evt_reservePair_peer_down", "", {"peer": fx.peer, "since": fx.now}),),
                sends=_send(fx, "out", "session:down"))


def _up(row: Row, ev: Event, f: object) -> Next:
    fx = _fx(f)
    return Next(row=_to(row, row.state, replace(_data(row), down_since=None)),
                emits=(Emit("evt_reservePair_peer_up", "", {"peer": fx.peer}),))


def _paired(row: Row, ev: Event, f: object) -> bool:
    return _fx(f).base.paired and isinstance(ev.body, St)


def _st(row: Row, ev: Event, f: object) -> Next:
    fx, st = _fx(f), ev.body
    assert isinstance(st, St)
    new = replace(_data(row), peer_st=st, peer_st_at=fx.now, stale=False)
    sends = tuple(s for m in ("out", "back", "in") for s in _send(fx, m, "session:peer_st", st))
    return Next(row=_to(row, row.state, new), sends=sends)


def _gw_plan(row: Row, ev: Event, f: object) -> tuple[tuple[int, ...], bool, bool]:
    """(новые отметки «не видит», «все не видят» после такта, менялось ли что-нибудь)."""
    fx, d, body = _fx(f), _data(row), ev.body
    assert isinstance(body, GwLinks)
    known = {g.slot for g in fx.gws or ()}
    marks = tuple(sorted(s for s in body.down if s in known))
    all_down = bool(known) and body.all_down
    return marks, all_down, (marks != tuple(sorted(d.gw_down)) or all_down != d.gw_all_down)


def _gw_guard(kind: str) -> Callable[[Row, Event, object], bool]:
    def guard(row: Row, ev: Event, f: object) -> bool:
        if not isinstance(ev.body, GwLinks) or _fx(f).gws is None:
            return False
        _marks, all_down, changed = _gw_plan(row, ev, f)
        was = _data(row).gw_all_down
        if kind == "all":
            return all_down and not was
        if kind == "back":
            return was and not all_down
        return changed
    return guard


def _gw(row: Row, ev: Event, f: object) -> Next:
    fx, d = _fx(f), _data(row)
    marks, all_down, _changed = _gw_plan(row, ev, f)
    names = {g.slot: g for g in fx.gws or ()}
    emits: list[Emit] = []
    for slot in marks:
        if slot not in d.gw_down:
            g = names[slot]
            emits.append(Emit("evt_reservePair_gateway_link_down", "",
                              {"gateway": {"id": slot, "name": g.name}, "peer": fx.peer, "since": g.since or fx.now}))
    for slot in d.gw_down:
        if slot not in marks and slot in names:          # слота больше нет — отметка уходит с ним молча
            emits.append(Emit("evt_reservePair_gateway_link_up", "",
                              {"gateway": {"id": slot, "name": names[slot].name}, "peer": fx.peer}))
    if all_down and not d.gw_all_down:
        since = min((names[s].since for s in marks if names[s].since), default=fx.now)
        emits.append(Emit("evt_reservePair_gateways_all_down", "", {"peer": fx.peer, "since": since}))
    return Next(row=_to(row, row.state, replace(d, gw_down=marks, gw_all_down=all_down)), emits=tuple(emits))


def _unpair(row: Row, ev: Event, f: object) -> Next:
    return Next(row=replace(row, state="down", step="", episode="", epoch=0, due=None, tries=0, why="",
                            data=SessionData()))


def _apart(row: Row, ev: Event, f: object) -> Next:
    fx, body = _fx(f), ev.body
    assert isinstance(body, LineApart)
    d = _data(row)
    new = replace(d, line_peer=body.line, closed_release=fx.now, peer_line=body.line,
                  peer_version=body.version or d.peer_version)
    sends = _send(fx, "pair", "word:need_release", LineSeen(version=body.version, line=body.line)) \
        if fx.base.pairing else ()
    return Next(row=_to(row, "down", new), sends=sends)


def _marks(row: Row, ev: Event, f: object) -> Next:
    body = ev.body
    assert isinstance(body, Marks)
    new = replace(_data(row), seen_ep=body.seen_ep, ep_told=body.ep_told, self_seen=body.self_seen)
    return Next(row=_to(row, row.state, new))


def _yes(row: Row, ev: Event, f: object) -> bool:
    return True


def _body(kind: type) -> Callable[[Row, Event, object], bool]:
    return lambda row, ev, f: isinstance(ev.body, kind)


ANY: Final = ("down", "up")
TABLE: Final[Sequence[Transition[object]]] = (
    Transition("session.T01", ANY, "word:session_opened", _body(Opened), _opened),
    Transition("session.T02", ("up",), "word:session_closed", _yes, _closed),
    Transition("session.T03", ANY, "start:session_reset", _yes, _reset),
    Transition("session.T04", ANY, "tick:liveness", _step_is("down"), _down),
    Transition("session.T05", ANY, "tick:liveness", _step_is("up"), _up),
    Transition("session.T06", ANY, "word:st", _paired, _st),
    Transition("session.T07", ANY, "tick:gw_links", _gw_guard("all"), _gw),
    Transition("session.T08", ANY, "tick:gw_links", _gw_guard("back"), _gw),
    Transition("session.T07b", ANY, "tick:gw_links", _gw_guard("marks"), _gw),
    Transition("session.T09", (), "unpair", _yes, _unpair),
    Transition("session.T10", ANY, "word:need_release", _body(LineApart), _apart, note="new"),
    Transition("session.T11", ANY, EV_MARKS, _body(Marks), _marks, note="new"),
)


def view(row: Row) -> SessionView:
    d = _data(row)
    up = row.state == "up"
    return SessionView(up=up, since=row.entered if up else None, down_since=d.down_since, peer_st=d.peer_st,
                       peer_st_at=d.peer_st_at, peer_version=d.peer_version, line_peer=d.line_peer)


def spec(engine: Engine, store: PairStore, pairing: Pairing, parts: StParts, slots: SlotsApi,
         clock: Clock) -> MachineSpec[object]:
    """Автомат `session` целиком: сборщик фактов читает строку пары, подтверждение пары (`PairView`), идёт ли
    сопряжение, свой записанный адрес, шлюзы своей линии и их снимки — в транзакции перехода."""

    def facts(cur: sqlite3.Cursor) -> object:
        peer = store.peer(cur)
        near = frozenset(r.machine for r in engine.rows())
        confirmed = True
        if "pair" in near:
            try:
                confirmed = engine.view(PairView, cur=cur).confirmed
            except Exception as e:                        # noqa: BLE001 — проекция не прочиталась: как подтверждена
                log.info("канал пары: проекция пары не прочиталась: %s", e)
        try:
            pairing_now = peer is None and pairing.role() is not None
        except Exception:                                 # noqa: BLE001 — роль не узнать: сопряжения не считаем
            pairing_now = False
        base = SessionFacts(paired=peer is not None, confirmed=confirmed, pairing=pairing_now, own=_own(parts))
        return Facts(base=base, now=clock.moment(), peer=peer.name if peer is not None else "", near=near,
                     gws=_gws(slots) if peer is not None else ())

    def initial() -> Row:
        return Row(machine=KEY, state="down", step="", episode="", epoch=0, rev=0, entered=clock.moment(), due=None,
                   tries=0, why="", data=SessionData())

    return MachineSpec(key=KEY, states=tuple(SESSION_STATES), events=EVENTS, table=TABLE, facts=facts,
                       initial=initial, data=SessionData)


def own_addr(host: str) -> Addr4 | None:
    """Свой записанный адрес для сверки «где меня видят»: только адрес IPv4 (имя здесь не разрешается)."""
    try:
        return Addr4(str(ipaddress.IPv4Address(str(host).strip())))
    except ValueError:
        return None


def _own(parts: StParts) -> Addr4 | None:
    try:
        return own_addr(parts.about().host)
    except Exception:                                     # noqa: BLE001 — не узнать: сверки нет
        return None


def _gws(slots: SlotsApi) -> tuple[GwSeen, ...] | None:
    """Шлюзы своей линии (`Slot.usable`) с именами и моментом «не видит» из их снимков."""
    try:
        out = []
        for s in slots.list():
            if not s.usable:
                continue
            snap = slots.snapshot(s.id)
            since = snap.rsv.since if snap is not None and snap.rsv is not None else ""
            out.append(GwSeen(slot=int(s.id), name=str(s.name), since=since))
        return tuple(out)
    except Exception as e:                                # noqa: BLE001 — шлюзы не прочитались: отметки не трогаем
        log.info("канал пары: шлюзы не прочитались: %s", e)
        return None


__all__ = ["EVENTS", "EV_MARKS", "Facts", "GwSeen", "KEY", "Marks", "TABLE", "own_addr", "spec", "view"]
