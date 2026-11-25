"""lead_tie.py — итоги переходов автомата `quorum_lead`: ничья о своём сервере.

Ничью видит машина лидера (`LeadTick.tie`); сроки считают правила по отметке `LeadData.tie`: эпизод открыт первым
тактом ничьей, сказан через `tie_s`, отбой — когда ничьей нет `tie_clear_s` подряд (`TieMark.over` — с какого момента
её нет). Сказанная отметка переживает перезапуск: эпизод не повторяется.
"""
from __future__ import annotations

from dataclasses import replace
from typing import Final

from awgbot.agent.reserve.fsm.table import Event, Next, Row
from awgbot.agent.reserve.quorum.lead_moves import count, data, emit, fx, peer_name, secs, tick, to
from awgbot.agent.reserve.quorum.model import TieMark

TIE: Final = "evt_reserveQuorum_tie"
TIE_OVER: Final = "evt_reserveQuorum_tie_over"


def _mark(row: Row, ev: Event, *, tie: bool) -> TieMark | None:
    """Отметка ничьей при такте с названным значением `tie`; такта или отметки нет — `None`."""
    t = tick(ev)
    return data(row).tie if t is not None and t.tie == tie else None


def g_begin(row: Row, ev: Event, f: object) -> bool:
    t, got = tick(ev), data(row).tie
    return t is not None and t.tie and (got is None or (not got.told and got.over is not None))


def begin(row: Row, ev: Event, f: object) -> Next:
    return Next(row=to(row, row.state, replace(data(row), tie=TieMark(since=fx(f).now, told=False))))


def g_long(row: Row, ev: Event, f: object) -> bool:
    s, got = fx(f), _mark(row, ev, tie=True)
    return (got is not None and not got.told and got.over is None
            and secs(s.now, got.since) >= s.base.timing.tie_s)


def told(row: Row, ev: Event, f: object) -> Next:
    s, d = fx(f), data(row)
    assert d.tie is not None
    said = emit(TIE, "leader", me=s.me, peer=peer_name(s.base), since=d.tie.since)
    return Next(row=to(row, "tie" if row.state == "leading" else row.state, replace(d, tie=replace(d.tie, told=True))),
                emits=(said,))


def g_again(row: Row, ev: Event, f: object) -> bool:
    got = _mark(row, ev, tie=True)
    return got is not None and got.told and got.over is not None


def again(row: Row, ev: Event, f: object) -> Next:
    d = data(row)
    assert d.tie is not None
    return Next(row=to(row, row.state, replace(d, tie=replace(d.tie, over=None))))


def g_unsaid(row: Row, ev: Event, f: object) -> bool:
    got = _mark(row, ev, tie=False)
    return got is not None and not got.told and got.over is None


def unsaid(row: Row, ev: Event, f: object) -> Next:
    return Next(row=to(row, row.state, replace(data(row), tie=None)))


def g_gone(row: Row, ev: Event, f: object) -> bool:
    got = _mark(row, ev, tie=False)
    return got is not None and got.told and got.over is None


def gone(row: Row, ev: Event, f: object) -> Next:
    d = data(row)
    assert d.tie is not None
    return Next(row=to(row, row.state, replace(d, tie=replace(d.tie, over=fx(f).now))))


def g_over(row: Row, ev: Event, f: object) -> bool:
    s, got = fx(f), _mark(row, ev, tie=False)
    return (got is not None and got.told and got.over is not None
            and secs(s.now, got.over) >= s.base.timing.tie_clear_s)


def _close(row: Row, ev: Event, f: object, variant: str, mark: TieMark) -> Next:
    s, d = fx(f), data(row)
    said = emit(TIE_OVER, variant, server=s.me, mine=True, **count(ev, d))
    return Next(row=to(row, "leading" if row.state == "tie" else row.state, replace(d, tie=mark)), emits=(said,))


def over(row: Row, ev: Event, f: object) -> Next:
    d = data(row)
    assert d.tie is not None
    return _close(row, ev, f, "fenced" if d.fenced is not None else "stayed", replace(d.tie, told=False))


def g_moved(row: Row, ev: Event, f: object) -> bool:
    """Мои пользователи у второй стороны: сказанная ничья кончилась переездом — отбой сейчас, а не через минуту дома
    с исходом «остались»."""
    got = data(row).tie
    return tick(ev) is not None and got is not None and got.told and fx(f).base.out == "away"


def moved(row: Row, ev: Event, f: object) -> Next:
    d = data(row)
    assert d.tie is not None
    return _close(row, ev, f, "moved", replace(d.tie, told=False, over=fx(f).now))


__all__ = ["again", "begin", "g_again", "g_begin", "g_gone", "g_long", "g_moved", "g_over", "g_unsaid", "gone",
           "moved", "over", "told", "unsaid"]
