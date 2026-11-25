"""lead_moves.py — итоги переходов автомата `quorum_lead` (`Transition.do`) и их охраны: общие части, состав линии,
ключи, слепота своего зонда. Ограждение — `lead_fence.py`, принятая эпоха — `lead_epoch.py`, ничья — `lead_tie.py`.
Чистые функции над строкой, событием и снимком перехода (`Snap`); часов, сети и базы здесь нет.

Снимок перехода — факты читателя (`LeadFacts`) и момент перехода: его ставит сборщик снимка (`lead_table.spec`), в
правилах часов нет.

Состояние строки следует данным (`to`): ограждение стоит — `fenced`; иначе сказанная ничья — `tie`; иначе `leading`;
`off` — пары нет. Срока строки (`Row.due`) у автомата нет: уведомление о несказанном ограждении приходит тактом
машины лидера.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime
from typing import Final

from awgbot.agent.reserve.fsm.table import Call, Emit, Event, Next, PairSay, Row
from awgbot.agent.reserve.pair.keys.model import GATEWAY_X0, RESERVE_X, KeysDone, KeysRenew
from awgbot.agent.reserve.quorum.model import (PROBE_SOCK_RETRY_S, QMEM_RESEND_S, LeadData, LeadFacts, LeadTick,
                                               ProbeSent, QKeysDone, QKeysDrop, QKeysSync, QuoStep, QuoTick)
from awgbot.agent.wire.quorum.members import MembersForm
from awgbot.agent.wire.quorum.nodes import parse_node
from awgbot.agent.wire.quorum.words import QMem, QMemOk
from awgbot.proto.types import Moment

CODE_CHANGED: Final = "evt_reservePair_code_changed"
ENABLED: Final = "evt_reserveQuorum_enabled"


@dataclass(frozen=True)
class Snap:
    """Снимок перехода: факты и «сейчас»."""
    base: LeadFacts
    now: Moment

    @property
    def me(self) -> str:
        """Имя своего сервера — полям событий (пусто — не названо: поля в событии нет)."""
        return self.base.me


# ── доступ к частям ──────────────────────────────────────────────────────────
def fx(f: object) -> Snap:
    assert isinstance(f, Snap)
    return f


def data(row: Row) -> LeadData:
    assert isinstance(row.data, LeadData)
    return row.data


def tick(ev: Event) -> LeadTick | None:
    return ev.body if isinstance(ev.body, LeadTick) else None


def step_is(ev: Event, step: QuoStep) -> bool:
    return isinstance(ev.body, QuoTick) and ev.body.step == step


def secs(later: Moment, earlier: Moment) -> float:
    return (datetime.fromisoformat(later) - datetime.fromisoformat(earlier)).total_seconds()


def older(now: Moment, at: Moment | None, seconds: int) -> bool:
    """Отметки нет либо ей не меньше `seconds`."""
    return at is None or secs(now, at) >= seconds


def to(row: Row, state: str, new: LeadData) -> Row:
    """Строка после перехода. Состояние следует данным: ограждение стоит — `fenced`; иначе сказанная ничья — `tie`;
    иначе `leading`; названное `off` (пары нет) остаётся `off`."""
    if new.fenced is not None:
        state = "fenced"
    elif state != "off":
        state = "tie" if new.tie is not None and new.tie.told else "leading"
    return replace(row, state=state, data=new, due=None)


def stay(row: Row, new: LeadData) -> Next:
    return Next(row=to(row, row.state, new))


def yes(row: Row, ev: Event, f: object) -> bool:
    return True


def same(row: Row, ev: Event, f: object) -> Next:
    return Next(row=row)


def voters(d: LeadData) -> int:
    """Голосующих в действующем составе (без лидера); состава нет — 0."""
    return len(d.active.members) - 1 if d.active is not None else 0


def pending(d: LeadData) -> bool:
    """Предложение ждёт `qmem_ok`: счёт идёт по двум составам."""
    return d.mine is not None and (d.active is None or d.mine.g > d.active.g)


def in_force(x: LeadFacts, d: LeadData) -> bool:
    """Правило лидера в силе: лишение кворума и возврат решает счёт «да»."""
    return x.leader and not x.q2 and not x.off and voters(d) >= 2


def settled(x: LeadFacts) -> bool:
    """Состав меняется только так: пользователи дома, хода и набора обновлений нет."""
    return x.out == "home" and not x.busy and not x.fleet


def peer_name(x: LeadFacts) -> str:
    """Имя второго сервера: как она назвала себя в `st`; ещё не сказала — по строке пары."""
    return x.peer_st.name if x.peer_st is not None and x.peer_st.name else x.peer


def emit(kind: str, variant: str = "", /, **fields: object) -> Emit:
    """Неизвестное значение полем не идёт: пустое имя и `None` в событие не кладутся."""
    return Emit(kind, variant, {k: v for k, v in fields.items() if v not in ("", None)})


def count(ev: Event, d: LeadData) -> dict[str, object]:
    """Счёт для события: «да» знает только такт машины — вне него поля `yes` нет."""
    t = tick(ev)
    if t is not None:
        return {"yes": t.yes, "voters": t.v}
    return {"voters": voters(d)}


# ── состав линии ─────────────────────────────────────────────────────────────
def g_first(row: Row, ev: Event, f: object) -> bool:
    x = fx(f).base
    return (step_is(ev, "refresh") and x.paired and x.side is not None and x.members is not None
            and data(row).mine is None)


def first(row: Row, ev: Event, f: object) -> Next:
    x = fx(f).base
    assert x.side is not None and x.members is not None
    mine = MembersForm(x.side, 1, x.members.form.members)
    d = data(row)
    return Next(row=to(row, "fenced" if d.fenced is not None else "leading", replace(d, mine=mine, qmem_at=None)))


def g_changed(row: Row, ev: Event, f: object) -> bool:
    x, mine = fx(f).base, data(row).mine
    return (step_is(ev, "refresh") and x.paired and x.side is not None and x.members is not None
            and mine is not None and x.members.form.members != mine.members and settled(x))


def changed(row: Row, ev: Event, f: object) -> Next:
    """Новое предложение поверх прежнего: номер больше всех выданных; названные второй стороной уже учтены —
    `ahead` поднимает `mine.g` выше каждого."""
    x, d = fx(f).base, data(row)
    assert d.mine is not None and x.members is not None
    mine = MembersForm(d.mine.l, d.mine.g + 1, x.members.form.members)
    return stay(row, replace(d, mine=mine, qmem_at=None))


def g_unpaired(row: Row, ev: Event, f: object) -> bool:
    x, d = fx(f).base, data(row)
    return (step_is(ev, "refresh") and (not x.paired or x.side is None)
            and (d.mine is not None or d.active is not None))


def cleared(row: Row, ev: Event, f: object) -> Next:
    d = data(row)
    new = replace(d, mine=None, active=None, acked_at=None, qmem_at=None)
    return Next(row=to(row, "fenced" if d.fenced is not None else "off", new))


def _ok(ev: Event, x: LeadFacts, d: LeadData) -> QMemOk | None:
    b = ev.body
    return b if isinstance(b, QMemOk) and b.l == x.side and d.mine is not None else None


def g_acked(row: Row, ev: Event, f: object) -> bool:
    d = data(row)
    b = _ok(ev, fx(f).base, d)
    return b is not None and d.mine is not None and b.g == d.mine.g and pending(d)


def acked(row: Row, ev: Event, f: object) -> Next:
    d = data(row)
    return stay(row, replace(d, active=d.mine, acked_at=fx(f).now))


def g_ahead(row: Row, ev: Event, f: object) -> bool:
    x, d = fx(f).base, data(row)
    b = _ok(ev, x, d)
    return b is not None and d.mine is not None and b.g > d.mine.g and settled(x)


def ahead(row: Row, ev: Event, f: object) -> Next:
    """Вторая сторона помнит поколение больше моего (я восстановлен из копии): предложение — выше названного."""
    x, d, b = fx(f).base, data(row), ev.body
    assert isinstance(b, QMemOk) and d.mine is not None
    members = x.members.form.members if x.members is not None else d.mine.members
    return stay(row, replace(d, mine=MembersForm(d.mine.l, b.g + 1, members), qmem_at=None))


def g_qmem(row: Row, ev: Event, f: object) -> bool:
    s, d = fx(f), data(row)
    return step_is(ev, "qmem") and pending(d) and s.base.peer_alive and older(s.now, d.qmem_at, QMEM_RESEND_S)


def qmem(row: Row, ev: Event, f: object) -> Next:
    d = data(row)
    assert d.mine is not None
    word = QMem(l=d.mine.l, g=d.mine.g, members=d.mine.members)
    return Next(row=to(row, row.state, replace(d, qmem_at=fx(f).now)), effects=(PairSay(word),))


# ── ключи: ящик кода и многочлен ключа кворума ───────────────────────────────
def g_no_box(row: Row, ev: Event, f: object) -> bool:
    x = fx(f).base
    return step_is(ev, "keys_ensure") and x.paired and not x.code_box


def renew(row: Row, ev: Event, f: object) -> Next:
    return Next(row=row, effects=(Call(KeysRenew(why="restored", code=True)),))


def g_renewed(row: Row, ev: Event, f: object) -> bool:
    b = ev.body
    return isinstance(b, KeysDone) and b.op == "renew" and b.renewed


def code_changed(row: Row, ev: Event, f: object) -> Next:
    return Next(row=row, emits=(emit(CODE_CHANGED, "restored", peer=peer_name(fx(f).base)),))


def g_confirmed(row: Row, ev: Event, f: object) -> bool:
    return step_is(ev, "wanted") and fx(f).base.keys_confirmed and not data(row).keys_ok


def confirmed(row: Row, ev: Event, f: object) -> Next:
    return stay(row, replace(data(row), keys_ok=True))


def g_poly_extra(row: Row, ev: Event, f: object) -> bool:
    x = fx(f).base
    return step_is(ev, "keys_sync") and x.members is not None and not x.members.enabled and not x.qkeys_fit


def poly_drop(row: Row, ev: Event, f: object) -> Next:
    return Next(row=row, effects=(Call(QKeysDrop()),))


def g_dropped(row: Row, ev: Event, f: object) -> bool:
    b = ev.body
    return isinstance(b, QKeysDone) and b.op == "drop" and b.ok and data(row).keys_ok


def dropped(row: Row, ev: Event, f: object) -> Next:
    return stay(row, replace(data(row), keys_ok=False))


def g_poly_wanted(row: Row, ev: Event, f: object) -> bool:
    x = fx(f).base
    return (step_is(ev, "keys_sync") and x.paired and x.side is not None and x.members is not None
            and x.members.enabled and not x.qkeys_fit)


def poly_sync(row: Row, ev: Event, f: object) -> Next:
    x = fx(f).base
    assert x.side is not None and x.members is not None
    xs = (RESERVE_X, *(parse_node(n)[1] + GATEWAY_X0 for n in x.members.gateways))
    return Next(row=row, effects=(Call(QKeysSync(t=x.members.t(x.side), xs=xs)),))


def g_synced(row: Row, ev: Event, f: object) -> bool:
    # многочлен поверх прежнего — смена порога, а не включение: о ней не говорится
    # исход пришёл после распада пары — состава нет, говорить не о чем
    b = ev.body
    return isinstance(b, QKeysDone) and b.op == "sync" and b.ok and b.first and fx(f).base.members is not None


def enabled(row: Row, ev: Event, f: object) -> Next:
    s = fx(f)
    assert s.base.members is not None
    names = dict(s.base.gw_names)
    # ссылки на слоты — по каталогу событий; имени слота в фактах нет — имя узла
    refs = [{"id": parse_node(n)[1], "name": names.get(parse_node(n)[1]) or n} for n in s.base.members.gateways]
    return Next(row=row, emits=(emit(ENABLED, peer=peer_name(s.base), me=s.me, gateways=refs),))


# ── слепота своего зонда ─────────────────────────────────────────────────────
def g_blind(row: Row, ev: Event, f: object) -> bool:
    b = ev.body
    return isinstance(b, ProbeSent) and not b.sent and data(row).blind_since is None


def blind(row: Row, ev: Event, f: object) -> Next:
    return stay(row, replace(data(row), blind_since=fx(f).now, blind_told=False))


def blind_limit(up_s: int) -> int:
    """Предел слепоты своего зонда: `up_s` — за столько кандидат со своим зрением успел бы решить, — но не меньше
    двух повторов сокета (у свежего зонда первый сокет может не встать)."""
    return max(up_s, 2 * PROBE_SOCK_RETRY_S)


def g_blind_long(row: Row, ev: Event, f: object) -> bool:
    s, b, d = fx(f), ev.body, data(row)
    return (isinstance(b, ProbeSent) and not b.sent and d.blind_since is not None and not d.blind_told
            and secs(s.now, d.blind_since) >= blind_limit(s.base.timing.up_s))


def blind_long(row: Row, ev: Event, f: object) -> Next:
    return stay(row, replace(data(row), blind_told=True))


def g_sees(row: Row, ev: Event, f: object) -> bool:
    b = ev.body
    return isinstance(b, ProbeSent) and b.sent and data(row).blind_since is not None


def sees(row: Row, ev: Event, f: object) -> Next:
    return stay(row, replace(data(row), blind_since=None, blind_told=False))


__all__ = ["Snap", "acked", "ahead", "blind", "blind_limit", "blind_long", "g_blind_long", "changed", "cleared", "code_changed", "confirmed", "count", "data",
           "dropped", "emit", "enabled", "first", "fx", "g_acked", "g_ahead", "g_blind", "g_changed", "g_confirmed",
           "g_dropped", "g_first", "g_no_box", "g_poly_extra", "g_poly_wanted", "g_qmem", "g_renewed", "g_sees",
           "g_synced", "g_unpaired", "in_force", "older", "peer_name", "pending", "poly_drop", "poly_sync", "qmem",
           "renew", "same", "secs", "sees", "settled", "stay", "step_is", "tick", "to", "voters", "yes"]
