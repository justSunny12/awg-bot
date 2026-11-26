"""qback_moves.py — итоги переходов автомата `quorum_back` (`Transition.do`) и их охраны: отъезд и возврат, решение
«забираю своих» и его снятие, ответы своих шлюзов, удаление пары. Чистые функции над строкой, событием и снимком
перехода (`Snap`); часов, сети и базы здесь нет.

Состояние у строки одно, и правила его не меняют: смена состояния снимает ждущие действия строки, и слово `qrel`
снятого решения пропало бы при следующем переходе. Отъезд и возврат правила читают фактами (`out`, `back`).

Слово `qrel` — действие того перехода, что снимает решение: каждому шлюзу, кому уходил `qtake`, одной попыткой.
Слова `qask` и `qtake` шлёт сторона — по номеру сработавшей строки, после записи на диск: правило только пишет.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Iterable

from awgbot.agent.quorum.model import Confirm, Rel, Take
from awgbot.agent.reserve.fsm.table import Effect, Event, GwSay, Next, Row, Send
from awgbot.agent.reserve.fsm.views import Taking
from awgbot.agent.reserve.move.table_model import QuorumBack
from awgbot.agent.reserve.quorum.cand_moves import Do, Guard, older, refresh, yes
from awgbot.agent.reserve.quorum.cand_take import slot_of
from awgbot.agent.reserve.quorum.qback_model import QBACK_RETRY_S, QBackData, QBackFacts, QBackTick, TakeReply, Took
from awgbot.agent.wire.quorum.words import QRel
from awgbot.proto.types import Moment


@dataclass(frozen=True)
class Snap:
    """Снимок перехода: факты и «сейчас»."""
    base: QBackFacts
    now: Moment


# ── доступ к частям ──────────────────────────────────────────────────────────
def fx(f: object) -> Snap:
    assert isinstance(f, Snap)
    return f


def data(row: Row) -> QBackData:
    assert isinstance(row.data, QBackData)
    return row.data


def tick(ev: Event) -> QBackTick | None:
    return ev.body if isinstance(ev.body, QBackTick) else None


def _taking(d: QBackData) -> Taking:
    assert d.taking is not None
    return d.taking


def stage(d: QBackData, name: str) -> bool:
    return d.taking is not None and d.taking.stage == name


def kept(d: QBackData, x: QBackFacts) -> bool:
    """Решение держится: событие возврату ушло, и возврат идёт — закрывает его только исход возврата."""
    return stage(d, "opened") and x.back != "idle"


def _away(x: QBackFacts) -> bool:
    """Возврат по решению возможен: отъезд, и строка возврата в покое."""
    return x.out == "away" and x.back == "idle"


def _qrel(d: QBackData, extra: Iterable[str] = ()) -> tuple[Effect, ...]:
    """`qrel` каждому своему шлюзу, кому уходил `qtake` (и названным шагом машины), по возрастанию имени; сервер и
    узел без слота пропускаются; обязательства не записаны — слов нет."""
    if d.took is None:
        return ()
    word = QRel(l=d.took.l, e=d.took.e)
    slots = [slot_of(node) for node in sorted({*d.took.nodes, *extra})]
    return tuple(GwSay(slot, word, mine=True, once=True) for slot in slots if slot)


def released(row: Row, s: Snap, extra: Iterable[str] = ()) -> Next:
    """Снять решение. Событие возврату не уходило — шлюзам `qrel`. Уходило (стадия `opened`), и отъезда больше нет —
    возврат состоялся: эпоха e + 1 у шлюзов стала фактом, слов нет, отметка срыва снята. Уходило, а отъезд длится —
    возврат не пошёл либо сорвался: `qrel` и отметка срыва, какая бы строка решение ни снимала."""
    d = data(row)
    if stage(d, "opened") and s.base.out != "away":
        return Next(row=replace(row, data=QBackData()))
    failed = s.now if stage(d, "opened") else d.failed_at
    new = replace(d, taking=None, took=None, no_since=None, failed_at=failed)
    return Next(row=replace(row, data=new), effects=_qrel(d, extra))


# ── удаление пары, конец отъезда ─────────────────────────────────────────────
def cleared(row: Row, ev: Event, f: object) -> Next:
    return Next(row=replace(row, data=QBackData()), effects=_qrel(data(row)))


def g_home(row: Row, ev: Event, f: object) -> bool:
    """Отъезда больше нет, а в строке от него что-то осталось."""
    x = fx(f).base
    return refresh(ev) and (x.out != "away" or not x.paired) and data(row) != QBackData()


def home(row: Row, ev: Event, f: object) -> Next:
    """Отъезда больше нет: решение, обязательства и отметка срыва — прочь. Событие возврату уходило — возврат
    состоялся: эпоха e + 1 у шлюзов стала фактом, слов нет. Иначе вернулись другим путём: поднятое своим «забираю» —
    назад."""
    d = data(row)
    effects = () if stage(d, "opened") else _qrel(d)
    return Next(row=replace(row, data=QBackData()), effects=effects)


def g_gone(row: Row, ev: Event, f: object) -> bool:
    """Решение есть, а машины нет: подтверждать и исполнять его некому."""
    d, x = data(row), fx(f).base
    return refresh(ev) and d.taking is not None and not kept(d, x) and not x.exists


def drop(row: Row, ev: Event, f: object) -> Next:
    return released(row, fx(f))


# ── такт машины кандидата своей линии ────────────────────────────────────────
def g_rel(row: Row, ev: Event, f: object) -> bool:
    t, d = tick(ev), data(row)
    return t is not None and isinstance(t.step, Rel) and d.taking is not None and not kept(d, fx(f).base)


def rel(row: Row, ev: Event, f: object) -> Next:
    t = tick(ev)
    assert t is not None and isinstance(t.step, Rel)
    return released(row, fx(f), t.step.nodes)


def confirm_of(ev: Event) -> Confirm | None:
    t = tick(ev)
    return t.step if t is not None and isinstance(t.step, Confirm) else None


def take_of(ev: Event) -> Take | None:
    t = tick(ev)
    return t.step if t is not None and isinstance(t.step, Take) else None


def g_decide(row: Row, ev: Event, f: object) -> bool:
    s, d = fx(f), data(row)
    x = s.base
    return (confirm_of(ev) is not None and d.taking is None and x.paired and x.side is not None and _away(x)
            and x.own_e is not None and older(s.now, d.failed_at, QBACK_RETRY_S))


def decide(row: Row, ev: Event, f: object) -> Next:
    """Первое подтверждение машины: решение и обязательства шлюзов — в строку раньше слов `qtake`. Эпоха решения —
    эпоха своего голосующего о клоне в этот миг: повторы круга идут под ней же."""
    s, d, t, step = fx(f), data(row), tick(ev), confirm_of(ev)
    x = s.base
    assert t is not None and step is not None and x.own_e is not None and x.side is not None
    taking = Taking(e=x.own_e, nodes=step.nodes, stage="confirm", paused=False, busy=0, ok=(), n=step.n)
    return Next(row=replace(row, data=replace(d, taking=taking, took=Took(l=x.side, e=x.own_e, nodes=step.nodes),
                                              no_since=t.no_since or s.now)))


def g_again(row: Row, ev: Event, f: object) -> bool:
    return confirm_of(ev) is not None and stage(data(row), "confirm")


def again(row: Row, ev: Event, f: object) -> Next:
    """Повтор круга: новый номер и узлы, которым `qtake` ещё не уходил, — им тоже пойдёт `qrel`."""
    d, step = data(row), confirm_of(ev)
    assert step is not None
    was = _taking(d)
    nodes = was.nodes + tuple(n for n in step.nodes if n not in was.nodes)
    took = replace(d.took, nodes=d.took.nodes + tuple(n for n in step.nodes if n not in d.took.nodes)) \
        if d.took is not None else None
    return Next(row=replace(row, data=replace(d, taking=replace(was, n=step.n, nodes=nodes), took=took)))


def g_take_off(row: Row, ev: Event, f: object) -> bool:
    """Подтверждений хватило, а возвращать по решению уже нечего либо возврат идёт другим путём."""
    return take_of(ev) is not None and stage(data(row), "confirm") and not _away(fx(f).base)


def g_take(row: Row, ev: Event, f: object) -> bool:
    return take_of(ev) is not None and stage(data(row), "confirm") and _away(fx(f).base)


def take(row: Row, ev: Event, f: object) -> Next:
    """Подтверждений большинство: событие возврату — той же транзакцией; дальше решение закрывает исход возврата."""
    d, t, step = data(row), tick(ev), take_of(ev)
    assert t is not None and step is not None
    v = len(t.tally.yes) + len(t.tally.no) + len(t.tally.silent)
    opened = replace(_taking(d), stage="opened", ok=step.nodes)
    return Next(row=replace(row, data=replace(d, taking=opened)),
                sends=(Send("back", Event("quorum:back", QuorumBack(y=len(t.tally.yes), v=v))),))


def g_lost(row: Row, ev: Event, f: object) -> bool:
    """В строке решение ждёт подтверждений, а в машине его нет: процесс перезапущен либо машина создана заново."""
    t = tick(ev)
    return (t is not None and t.step is None and stage(data(row), "confirm") and not t.confirming
            and not t.decided)


def g_failed(row: Row, ev: Event, f: object) -> bool:
    """Событие возврату ушло, а возврат не идёт при отъезде: он не начался либо сорвался."""
    t = tick(ev)
    return t is not None and t.step is None and stage(data(row), "opened") and _away(fx(f).base)



# ── ответы своих шлюзов на «забираю» ─────────────────────────────────────────
def _reply(row: Row, ev: Event) -> TakeReply | None:
    d, r = data(row), ev.body
    if not isinstance(r, TakeReply) or not stage(d, "confirm") or r.e != _taking(d).e:
        return None
    return r


def g_take_ok(row: Row, ev: Event, f: object) -> bool:
    r = _reply(row, ev)
    return r is not None and r.node in _taking(data(row)).nodes and r.node not in _taking(data(row)).ok


def take_ok(row: Row, ev: Event, f: object) -> Next:
    d = data(row)
    assert isinstance(ev.body, TakeReply)
    return Next(row=replace(row, data=replace(d, taking=replace(_taking(d), ok=_taking(d).ok + (ev.body.node,)))))


def g_take_no(row: Row, ev: Event, f: object) -> bool:
    r = _reply(row, ev)
    return r is not None and r.node in _taking(data(row)).ok


def take_no(row: Row, ev: Event, f: object) -> Next:
    """Отказавший из подтвердивших уходит; из тех, кому ушёл `qtake`, — нет: ему ещё пойдёт `qrel`."""
    d = data(row)
    assert isinstance(ev.body, TakeReply)
    remain = tuple(n for n in _taking(d).ok if n != ev.body.node)
    return Next(row=replace(row, data=replace(d, taking=replace(_taking(d), ok=remain))))


__all__ = ["Do", "Guard", "Snap", "again", "cleared", "data", "decide", "drop", "fx", "g_again", "g_decide", "g_failed",
           "g_gone", "g_home", "g_lost", "g_rel", "g_take", "g_take_no", "g_take_off", "g_take_ok", "home", "kept",
           "rel", "released", "stage", "take", "take_no", "take_ok", "tick", "yes"]
