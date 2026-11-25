"""cand_moves.py — итоги переходов автомата `quorum_cand` (`Transition.do`) и их охраны: общие части, состав линии
второй стороны, отметка эпохи её линии, удаление пары. Решение «забираю» и его снятие — `cand_take.py`.
Чистые функции над строкой, событием и снимком перехода (`Snap`); часов, сети и базы здесь нет.

Снимок перехода — факты читателя (`CandFacts`) и момент перехода: его ставит сборщик снимка (`cand_table.spec`), в
правилах часов нет.

Состояние строки следует данным (`to`): окно аварийного кода открыто — `code`; иначе сказанная ничья — `tie`; иначе
состав её линии известен (действующий либо предложенный) — `quiet`; иначе `off`. Срока строки (`Row.due`) у автомата
нет: сроки стадий считает сверка такта по отметкам в данных.

Слова шлюзам основы и второй стороне по итогам этих правил (`qmem_ok`, ответ `qstate`) шлёт сторона после записи на
диск — по номеру сработавшей строки: правило только пишет.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime
from typing import Callable, Literal

from awgbot.agent.reserve.fsm.table import Emit, Event, Next, Row
from awgbot.agent.reserve.quorum.cand_model import CandData, CandFacts, CandTick
from awgbot.agent.reserve.quorum.model import QuoTick
from awgbot.agent.wire.quorum.members import MembersForm
from awgbot.agent.wire.quorum.words import QMem, QState
from awgbot.proto.types import Moment

Guard = Callable[[Row, Event, object], bool]
Do = Callable[[Row, Event, object], Next]
Note = Literal["", "chg", "new", "form", "unreach"]


@dataclass(frozen=True)
class Snap:
    """Снимок перехода: факты и «сейчас»."""
    base: CandFacts
    now: Moment


# ── доступ к частям ──────────────────────────────────────────────────────────
def fx(f: object) -> Snap:
    assert isinstance(f, Snap)
    return f


def data(row: Row) -> CandData:
    assert isinstance(row.data, CandData)
    return row.data


def tick(ev: Event) -> CandTick | None:
    return ev.body if isinstance(ev.body, CandTick) else None


def refresh(ev: Event) -> bool:
    """Шаг сверки такта `reserve.quorum`."""
    return isinstance(ev.body, QuoTick) and ev.body.step == "refresh"


def secs(later: Moment, earlier: Moment) -> float:
    return (datetime.fromisoformat(later) - datetime.fromisoformat(earlier)).total_seconds()


def older(now: Moment, at: Moment | None, seconds: int) -> bool:
    """Отметки нет либо ей не меньше `seconds`."""
    return at is None or secs(now, at) >= seconds


def to(row: Row, new: CandData) -> Row:
    """Строка после перехода. Состояние следует данным: окно кода открыто — `code`; иначе сказанная ничья — `tie`;
    иначе состав её линии известен — `quiet`; иначе `off`."""
    if new.code.open:
        state = "code"
    elif new.tie is not None and new.tie.told:
        state = "tie"
    elif new.peer is not None or new.peer_next is not None:
        state = "quiet"
    else:
        state = "off"
    return replace(row, state=state, data=new, due=None)


def stay(row: Row, new: CandData) -> Next:
    return Next(row=to(row, new))


def yes(row: Row, ev: Event, f: object) -> bool:
    return True


def emit(kind: str, variant: str = "", /, **fields: object) -> Emit:
    """Неизвестное значение полем не идёт: пустое имя и `None` в событие не кладутся."""
    return Emit(kind, variant, {k: v for k, v in fields.items() if v not in ("", None)})


def me_name(x: CandFacts) -> str:
    """Имя своего сервера — полям событий: не названо — буква своей линии (линия второй стороны — `x.side`); линии
    нет — пусто (поля в событии нет)."""
    if x.me:
        return x.me
    if x.side is None:
        return ""
    return "b" if x.side == "a" else "a"


# ── пары нет ─────────────────────────────────────────────────────────────────
def cleared(row: Row, ev: Event, f: object) -> Next:
    """Пары нет — нет ни её линии, ни решений о ней: обязательства шлюзов её основы кончаются сроком сами, канала
    к ним после удаления пары нет."""
    return stay(row, CandData())


def g_unpaired(row: Row, ev: Event, f: object) -> bool:
    # пустая строка не переписывается: иначе правило срабатывало бы каждым тактом и заслоняло следующие строки
    return refresh(ev) and not fx(f).base.paired and data(row) != CandData()


# ── состав её линии ──────────────────────────────────────────────────────────
def form_of(m: QMem) -> MembersForm | None:
    """Состав из слова; не по форме (нет второго сервера, чужой шлюз, повтор) — `None`: слово не принимается."""
    try:
        return MembersForm.from_dict({"l": m.l, "g": m.g, "members": m.members})
    except ValueError:
        return None


def g_qmem(row: Row, ev: Event, f: object) -> bool:
    x, d, m = fx(f).base, data(row), ev.body
    if not isinstance(m, QMem) or not x.paired or x.side is None or m.l != x.side:
        return False
    form = form_of(m)
    if form is None or form.g <= (d.peer.g if d.peer is not None else 0):
        return False
    if d.peer_next is not None and form.g < d.peer_next.g:
        return False
    return form != d.peer_next                      # повтор того же предложения — петля


def qmem(row: Row, ev: Event, f: object) -> Next:
    """Её состав: предложенный ложится в строку раньше ответа `qmem_ok`; действующим он становится, когда её `st`
    назвал его поколение, — до того счёт идёт по обоим составам."""
    x, d = fx(f).base, data(row)
    assert isinstance(ev.body, QMem)
    form = form_of(ev.body)
    assert form is not None
    if x.st_g >= form.g:
        return stay(row, replace(d, peer=form, peer_next=None))
    return stay(row, replace(d, peer_next=form))


def g_promote(row: Row, ev: Event, f: object) -> bool:
    x, d = fx(f).base, data(row)
    return refresh(ev) and x.paired and d.peer_next is not None and x.st_g >= d.peer_next.g


def promote(row: Row, ev: Event, f: object) -> Next:
    d = data(row)
    return stay(row, replace(d, peer=d.peer_next, peer_next=None))


# ── отметка эпохи её линии ───────────────────────────────────────────────────
def g_qstate(row: Row, ev: Event, f: object) -> bool:
    """Её лидер следует и ждёт моего слова; пока у меня решение о её линии, обязательства или приём — эпоху ей не
    возвращаю."""
    x, d, w = fx(f).base, data(row), ev.body
    return (isinstance(w, QState) and x.paired and w.l == x.side and w.holder == "peer" and d.taking is None
            and d.took is None and x.inn.state == "idle")


def qstate(row: Row, ev: Event, f: object) -> Next:
    """Отметка строго выше и названной лидером эпохи, и эпохи, под которой этот сервер принимал её пользователей:
    номер, под которым писал свой гость, лидеру не возвращается. Отметка не убывает; строка срабатывает и без
    перемены — по её номеру сторона отвечает лидеру."""
    x, d = fx(f).base, data(row)
    assert isinstance(ev.body, QState)
    return stay(row, replace(d, line_e=max(d.line_e, x.inn.epoch + 1, ev.body.e + 1)))


__all__ = ["Do", "Guard", "Note", "Snap", "cleared", "data", "emit", "form_of", "fx", "g_promote", "g_qmem", "g_qstate", "g_unpaired",
           "me_name", "older", "promote", "qmem", "qstate", "refresh", "secs", "stay", "tick", "to", "yes"]
