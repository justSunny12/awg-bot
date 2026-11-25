"""lead_tie.py — итоги переходов автомата `quorum_lead`: ничья о своём сервере.

Ничью видит машина лидера (`LeadTick.tie`); сроки считают правила по отметке `LeadData.tie`: эпизод открыт первым
тактом ничьей, сказан через `tie_s`, отбой — когда ничьей нет `tie_clear_s` подряд (`TieMark.over` — с какого момента
её нет). Сказанная отметка переживает перезапуск: эпизод не повторяется. Счёт сказанной ничьей (`TieMark.yes`, `v`) —
последнего такта дома: отбою «переехали» его уже не посчитать — машину лидера к нему сменила машина отъезда.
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
    """Ничья сказана: кто видит и кто нет — по счёту машины, справка своего ответчика — какая есть."""
    s, d, t = fx(f), data(row), tick(ev)
    assert d.tie is not None and t is not None
    info = t.info
    said = emit(TIE, "leader", me=s.me, peer=peer_name(s.base), since=d.tie.since, see=list(t.see), no=list(t.no),
                online=info.hs if info is not None else None, flow=info.flow if info is not None else None,
                info_at=info.at if info is not None else None)
    return Next(row=to(row, row.state, replace(d, tie=replace(d.tie, told=True, yes=t.yes, v=t.v))), emits=(said,))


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


def over(row: Row, ev: Event, f: object) -> Next:
    s, d = fx(f), data(row)
    assert d.tie is not None
    said = emit(TIE_OVER, "fenced" if d.fenced is not None else "stayed", server=s.me, mine=True, **count(ev, d))
    return Next(row=to(row, row.state, replace(d, tie=replace(d.tie, told=False))), emits=(said,))


def g_moved(row: Row, ev: Event, f: object) -> bool:
    """Мои пользователи у второй стороны: сказанная ничья кончилась переездом — отбой сейчас, а не через минуту дома
    с исходом «остались»."""
    got = data(row).tie
    return tick(ev) is not None and got is not None and got.told and fx(f).base.out == "away"


def moved(row: Row, ev: Event, f: object) -> Next:
    """Счёт — последнего такта дома; его нет — отметка закрыта без уведомления."""
    s, d = fx(f), data(row)
    assert d.tie is not None
    mark = replace(d.tie, told=False, over=s.now)
    said = (emit(TIE_OVER, "moved", server=s.me, mine=True, yes=d.tie.yes, voters=d.tie.v),) if d.tie.v else ()
    return Next(row=to(row, row.state, replace(d, tie=mark)), emits=said)


def g_count(row: Row, ev: Event, f: object) -> bool:
    """Счёт сказанной ничьей сменился, пользователи дома — запомнить: строка стоит последней в такте."""
    x, t, got = fx(f).base, tick(ev), data(row).tie
    return (t is not None and got is not None and got.told and x.out == "home" and not x.q2
            and (got.yes, got.v) != (t.yes, t.v))


def counted(row: Row, ev: Event, f: object) -> Next:
    d, t = data(row), tick(ev)
    assert d.tie is not None and t is not None
    return Next(row=to(row, row.state, replace(d, tie=replace(d.tie, yes=t.yes, v=t.v))))


__all__ = ["again", "begin", "counted", "g_again", "g_begin", "g_count", "g_gone", "g_long", "g_moved", "g_over",
           "g_unsaid", "gone", "moved", "over", "told", "unsaid"]
