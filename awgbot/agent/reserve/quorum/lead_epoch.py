"""lead_epoch.py — итоги переходов автомата `quorum_lead`: принятая чужая эпоха, её возврат словом второй стороны,
слово следования, отметки отъезда по принятой эпохе.

Право записи после принятия возвращает только слово `qstate{holder: peer}` второй стороны: ни такт машины лидера, ни
шаг такта кворума, ни факт «моих у неё нет» роль держателя при стоящей отметке принятия не ставят.
"""
from __future__ import annotations

from dataclasses import replace
from typing import Final

from awgbot.agent.reserve.fsm.table import Event, Next, PairSay, Row
from awgbot.agent.reserve.fsm.views import Fenced
from awgbot.agent.reserve.quorum.lead_moves import data, emit, fx, in_force, older, step_is, tick, to, voters
from awgbot.agent.reserve.quorum.model import EPOCH_SPAN, QSTATE_RESEND_S, Adopted, LeadFacts, ProbeEpoch
from awgbot.agent.wire.quorum.nodes import other_side
from awgbot.agent.wire.quorum.words import QState

UNFENCED: Final = "evt_reserveQuorum_unfenced"
IDLE: Final = "idle"                     # слово приёма в `st`: чужих пользователей вторая сторона не несёт


# ── принятие ─────────────────────────────────────────────────────────────────
def _acceptable(x: LeadFacts, e: int) -> bool:
    """Эпоха больше моей и в разумных пределах; в ходе передачи кнопкой эпоха пробы — поднятая кандидатом после
    «забираю», а не факт; гость уступает только с перенесённым хвостом из открытия."""
    moving = x.out not in ("home", "away")
    return x.jrn.epoch < e <= x.jrn.epoch + EPOCH_SPAN and not moving and (not x.guest or x.tail_moved)


def g_probe(row: Row, ev: Event, f: object) -> bool:
    b, x = ev.body, fx(f).base
    return isinstance(b, ProbeEpoch) and not x.q2 and _acceptable(x, b.e)


def g_self_word(row: Row, ev: Event, f: object) -> bool:
    b, x = ev.body, fx(f).base
    return isinstance(b, QState) and b.holder == "self" and b.l == x.side and _acceptable(x, b.e)


def adopt(row: Row, ev: Event, f: object) -> Next:
    """Эпоху держит вторая сторона: отметка принятия — тем же переходом, что роль журнала (писатель читает эпоху из
    неё); ограждение кворума закрыто — держатель не я."""
    b, s = ev.body, fx(f)
    if isinstance(b, ProbeEpoch):
        e, who = b.e, b.who
    else:
        assert isinstance(b, QState)
        e, who = b.e, other_side(b.l)
    new = replace(data(row), adopted=Adopted(e=e, at=s.now, who=who), granted=0, qstate_at=None, fenced=None)
    return Next(row=to(row, "leading" if row.state == "fenced" else row.state, new), role="following",
                role_why="adopt")


# ── возврат эпохи словом второй стороны ──────────────────────────────────────
def _granted(row: Row, ev: Event, f: object) -> bool:
    b, x, d = ev.body, fx(f).base, data(row)
    return (isinstance(b, QState) and b.holder == "peer" and b.l == x.side and d.adopted is not None
            and x.jrn.holder == "peer" and x.jrn.epoch < b.e <= x.jrn.epoch + EPOCH_SPAN and x.out == "home"
            and not x.guest)


def g_back_fenced(row: Row, ev: Event, f: object) -> bool:
    return _granted(row, ev, f) and in_force(fx(f).base, data(row))


def g_back_free(row: Row, ev: Event, f: object) -> bool:
    return _granted(row, ev, f) and not in_force(fx(f).base, data(row))


def back_fenced(row: Row, ev: Event, f: object) -> Next:
    """Эпоха — названная второй стороной; правило лидера в силе — с ограждением кворума: право записи вернёт
    большинство «да». Стоявшее ограждение продолжает свой эпизод, иначе эпизод новый и не сказанный."""
    b, s, d = ev.body, fx(f), data(row)
    assert isinstance(b, QState)
    old = d.fenced
    fenced = Fenced(since=old.since if old is not None else s.now, told=old.told if old is not None else False,
                    start=False, hold=False)
    new = replace(d, adopted=None, granted=b.e, adopt_told=0, qstate_at=None, fenced=fenced)
    return Next(row=to(row, "fenced", new, due=s.wait_back), role="fenced", role_why="back")


def back_free(row: Row, ev: Event, f: object) -> Next:
    b, s, d = ev.body, fx(f), data(row)
    assert isinstance(b, QState)
    old = d.fenced
    said = old is not None and old.told
    new = replace(d, adopted=None, granted=b.e, adopt_told=0, qstate_at=None, fenced=None)
    emits = (emit(UNFENCED, server=s.me, voters=voters(d)),) if said else ()
    return Next(row=to(row, "leading" if row.state == "fenced" else row.state, new), emits=emits, role="holder",
                role_why="back")


# ── следование ───────────────────────────────────────────────────────────────
def g_wait(row: Row, ev: Event, f: object) -> bool:
    """Кворум «да» под принятой эпохой: права записи не даёт — отметка «жду её слова» раз на эпизод принятия."""
    d, t = data(row), tick(ev)
    return t is not None and t.step == "unfence" and d.adopted is not None and d.adopt_told != d.adopted.e


def wait(row: Row, ev: Event, f: object) -> Next:
    d = data(row)
    assert d.adopted is not None
    return Next(row=to(row, row.state, replace(d, adopt_told=d.adopted.e)))


def g_qstate(row: Row, ev: Event, f: object) -> bool:
    s, d = fx(f), data(row)
    return (step_is(ev, "qstate") and d.adopted is not None and s.base.side is not None and s.base.peer_alive
            and older(s.now, d.qstate_at, QSTATE_RESEND_S))


def qstate(row: Row, ev: Event, f: object) -> Next:
    s = fx(f)
    assert s.base.side is not None
    word = QState(l=s.base.side, e=s.base.jrn.epoch, holder="peer", r="follower")
    return Next(row=to(row, row.state, replace(data(row), qstate_at=s.now)), effects=(PairSay(word),))


# ── отъезд по принятой эпохе: отметки ────────────────────────────────────────
def _away(row: Row, ev: Event, f: object) -> Adopted | None:
    x, got = fx(f).base, data(row).adopted
    if not step_is(ev, "adopted") or got is None or x.out != "away" or got.hosting_seen or not x.peer_alive:
        return None
    return got


def g_hosting(row: Row, ev: Event, f: object) -> bool:
    x = fx(f).base
    return (_away(row, ev, f) is not None and x.peer_st is not None and x.peer_st.inn != IDLE
            and not x.peer_idle)


def hosting(row: Row, ev: Event, f: object) -> Next:
    d = data(row)
    assert d.adopted is not None
    return Next(row=to(row, row.state, replace(d, adopted=replace(d.adopted, hosting_seen=True))))


def g_idle(row: Row, ev: Event, f: object) -> bool:
    got = _away(row, ev, f)
    return got is not None and not got.idle_seen and fx(f).base.peer_idle


def idle(row: Row, ev: Event, f: object) -> Next:
    d = data(row)
    assert d.adopted is not None
    return Next(row=to(row, row.state, replace(d, adopted=replace(d.adopted, idle_seen=True))))


# ── отметка принятия снята соседями ──────────────────────────────────────────
def g_adopted(row: Row, ev: Event, f: object) -> bool:
    return data(row).adopted is not None


def g_passed(row: Row, ev: Event, f: object) -> bool:
    return data(row).adopted is not None and fx(f).base.jrn.holder == "self"


def forget(row: Row, ev: Event, f: object) -> Next:
    return Next(row=to(row, row.state, replace(data(row), adopted=None, adopt_told=0, qstate_at=None)))


__all__ = ["adopt", "back_fenced", "back_free", "forget", "g_adopted", "g_back_fenced", "g_back_free", "g_hosting",
           "g_idle", "g_passed", "g_probe", "g_qstate", "g_self_word", "g_wait", "hosting", "idle", "qstate", "wait"]
