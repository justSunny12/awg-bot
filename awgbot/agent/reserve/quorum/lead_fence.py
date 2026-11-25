"""lead_fence.py — итоги переходов автомата `quorum_lead`: ограждение кворума (старт, лишение, возврат, снятие при
выключенном кворуме и без пары), правило лидера гостевого экземпляра, удаление пары.

Ограждение — одно поле `LeadData.fenced`; роль журнала идёт тем же переходом (`Next.role`, код — `Next.role_why`).
Причина журнала у ограждения одна на эпизод: старт — `start` (и у гостя, ждущего состав: ожидание — отметка `hold`
в данных, иначе снятие ожидания пришлось бы писать двумя кодами), лишение и ограждение после возврата эпохи — `quorum`.
"""
from __future__ import annotations

from dataclasses import replace
from typing import Callable, Final

from awgbot.agent.reserve.fsm.table import Due, Emit, Event, Next, Row
from awgbot.agent.reserve.fsm.views import Fenced
from awgbot.agent.reserve.quorum.lead_moves import count, data, emit, fx, in_force, secs, step_is, tick, to, voters
from awgbot.agent.reserve.quorum.model import Armed, GuestMembers, LeadData, LeadFacts

FENCED: Final = "evt_reserveQuorum_fenced"
UNFENCED: Final = "evt_reserveQuorum_unfenced"
QUORUM_WHY: Final = ("quorum", "start")    # причины журнала, которые ставит и снимает этот автомат
BRIEF_OFF: Final = ("keys", "not_acked")   # выключено только у меня и ненадолго: вторая сторона ещё может решать
Guard = Callable[[Row, Event, object], bool]


def unarmed(x: LeadFacts, d: LeadData) -> bool:
    """Гость держит эпоху по решению о переезде, а большинства «да» под ней ещё не было: право записи без голосов."""
    return x.guest and x.jrn.holder == "self" and x.jrn.epoch >= 1 and (d.armed is None or d.armed.e != x.jrn.epoch)


def _fence(row: Row, fenced: Fenced, why: str, due: Due | None, emits: tuple[Emit, ...] = ()) -> Next:
    return Next(row=to(row, "fenced", replace(data(row), fenced=fenced), due=due), emits=emits,
                role="fenced", role_why=why)


def _unfence_why(fenced: Fenced) -> str:
    return "unfence_start" if fenced.start else "unfence_quorum"


# ── старт ────────────────────────────────────────────────────────────────────
def g_start(row: Row, ev: Event, f: object) -> bool:
    """Старт процесса: лидер дома под правилом — без права записи до первого большинства «да». Журнал, где
    держатель не я, ограждения не принимает: отметки нет."""
    x, d = fx(f).base, data(row)
    return (not x.guest and x.paired and x.out == "home" and in_force(x, d) and d.fenced is None
            and d.adopted is None and x.jrn.holder == "self")


def start(row: Row, ev: Event, f: object) -> Next:
    # на старте не слышан никто: большинство ещё возможно — срок тишины старта
    s = fx(f)
    return _fence(row, Fenced(since=s.now, told=False, start=True, hold=False), "fence_start", s.wait_quiet)


def g_first_tick(row: Row, ev: Event, f: object) -> bool:
    """Машина новая (старта процесса не было либо её пересоздали) и ограждена «стартом» — отметка первым тактом."""
    x, d, t = fx(f).base, data(row), tick(ev)
    return (t is not None and t.fresh and t.fenced and t.starting and t.v >= 2 and d.fenced is None
            and d.adopted is None and x.jrn.holder == "self")


def first_tick(row: Row, ev: Event, f: object) -> Next:
    s, t = fx(f), tick(ev)
    assert t is not None
    return _fence(row, Fenced(since=s.now, told=False, start=True, hold=False), "fence_start",
                  s.wait_quiet if t.hopeful else s.wait_start)


# ── лишение кворума и уведомление о несказанном ограждении ───────────────────
def g_lost(row: Row, ev: Event, f: object) -> bool:
    x, d, t = fx(f).base, data(row), tick(ev)
    return (t is not None and t.step == "fence" and d.fenced is None and d.adopted is None
            and x.jrn.holder == "self")


def lost(row: Row, ev: Event, f: object) -> Next:
    s = fx(f)
    said = emit(FENCED, server=s.me, since=s.now, **count(ev, data(row)))
    return _fence(row, Fenced(since=s.now, told=True, start=False, hold=False), "fence_quorum", None, (said,))


def g_long(row: Row, ev: Event, f: object) -> bool:
    """Несказанное ограждение держится дольше срока: старт — `max(down_s, yes_window_s)`, а пока неслышанные
    голосующие ещё дают большинство — не меньше `start_quiet_s`; после возврата эпохи словом — `down_s`."""
    s, d, t = fx(f), data(row), tick(ev)
    fenced = d.fenced
    if t is None or fenced is None or fenced.told or fenced.hold or not t.fenced:
        return False
    timing = s.base.timing
    if not fenced.start:
        return secs(s.now, fenced.since) >= timing.down_s
    wait = max(timing.down_s, timing.yes_window_s)
    if t.hopeful:
        wait = max(wait, timing.start_quiet_s)
    return t.starting and secs(s.now, fenced.since) >= wait


def g_due(row: Row, ev: Event, f: object) -> bool:
    fenced = data(row).fenced
    return fenced is not None and not fenced.told and not fenced.hold


def tell(row: Row, ev: Event, f: object) -> Next:
    s, d = fx(f), data(row)
    assert d.fenced is not None
    said = emit(FENCED, server=s.me, since=d.fenced.since, **count(ev, d))
    return Next(row=to(row, "fenced", replace(d, fenced=replace(d.fenced, told=True))), emits=(said,))


# ── возврат к лидерству ──────────────────────────────────────────────────────
def g_hook(row: Row, ev: Event, f: object) -> bool:
    """Гость, чей адрес приёма у основы: «да» голосов права записи не вернут — строка стоит раньше возврата."""
    x, t = fx(f).base, tick(ev)
    return t is not None and t.step == "unfence" and data(row).fenced is not None and x.guest and x.hook_foreign


def g_back(told: bool) -> Guard:
    def guard(row: Row, ev: Event, f: object) -> bool:
        d, t = data(row), tick(ev)
        fenced = d.fenced
        return (t is not None and t.step == "unfence" and fenced is not None and not fenced.hold
                and d.adopted is None and fenced.told == told)
    return guard


def back(row: Row, ev: Event, f: object) -> Next:
    s, d = fx(f), data(row)
    assert d.fenced is not None
    emits = (emit(UNFENCED, server=s.me, **count(ev, d)),) if d.fenced.told else ()
    return Next(row=to(row, "leading", replace(d, fenced=None)), emits=emits, role="holder",
                role_why=_unfence_why(d.fenced))


def g_off(row: Row, ev: Event, f: object) -> bool:
    """Правило лидера не в силе (я не лидер линии, кворум выключен, голосующих меньше двух), а ограждение стоит —
    снять: без голосующих решений лидер не лишается. Держится: в ходе переезда, у гостя в ожидании состава и когда
    выключено только у меня и ненадолго."""
    x, d, t = fx(f).base, data(row), tick(ev)
    fenced = d.fenced
    if t is None and not step_is(ev, "wanted"):
        return False
    if fenced is None or fenced.hold or d.adopted is not None or x.out != "home" or x.busy or x.waiting:
        return False
    v = t.v if t is not None else voters(d)
    brief = bool(x.off) and all(o.code in BRIEF_OFF for o in x.off)
    return (not x.leader or bool(x.off) or v < 2) and not brief


def off(row: Row, ev: Event, f: object) -> Next:
    x, d = fx(f).base, data(row)
    assert d.fenced is not None
    new = to(row, "leading", replace(d, fenced=None))
    if x.guest and x.hook_foreign:
        return Next(row=new)                   # журнал гостя огорожен своей причиной: её снимает не кворум
    return Next(row=new, role="holder", role_why=_unfence_why(d.fenced))


def g_stale(row: Row, ev: Event, f: object) -> bool:
    """Право записи журналу вернули мимо правила лидера (возврат домой, рычаг): эпизод закрыт без слова."""
    x, fenced = fx(f).base, data(row).fenced
    return (tick(ev) is not None and fenced is not None and not fenced.start and not fenced.hold
            and x.jrn.role == "holder")


def stale(row: Row, ev: Event, f: object) -> Next:
    return Next(row=to(row, "leading", replace(data(row), fenced=None)))


# ── гость: эпоха по решению и ожидание состава ───────────────────────────────
def g_armed(row: Row, ev: Event, f: object) -> bool:
    x, d, t = fx(f).base, data(row), tick(ev)
    return t is not None and unarmed(x, d) and not t.fenced and t.v >= 1 and 2 * t.yes >= t.v


def armed(row: Row, ev: Event, f: object) -> Next:
    s = fx(f)
    return Next(row=to(row, row.state, replace(data(row), armed=Armed(e=s.base.jrn.epoch, at=s.now))))


def g_disarmed(row: Row, ev: Event, f: object) -> bool:
    x, d = fx(f).base, data(row)
    return tick(ev) is not None and d.armed is not None and unarmed(x, d)


def disarmed(row: Row, ev: Event, f: object) -> Next:
    return Next(row=to(row, row.state, replace(data(row), armed=None)))


def g_guest_start(row: Row, ev: Event, f: object) -> bool:
    x, d = fx(f).base, data(row)
    if not (x.guest and x.waiting) or (d.fenced is not None and d.fenced.hold) or x.jrn.holder != "self":
        return False
    return not (unarmed(x, d) and x.jrn.role != "fenced" and not x.hook_foreign)


def guest_start(row: Row, ev: Event, f: object) -> Next:
    s, old = fx(f), data(row).fenced
    fenced = Fenced(since=old.since if old is not None else s.now, told=old.told if old is not None else False,
                    start=True, hold=True)
    return _fence(row, fenced, "fence_start", None)


def g_members(row: Row, ev: Event, f: object) -> bool:
    b, fenced = ev.body, data(row).fenced
    return (isinstance(b, GuestMembers) and b.l is not None and bool(b.members) and fenced is not None
            and fenced.hold)


def members_in(row: Row, ev: Event, f: object) -> Next:
    d = data(row)
    assert d.fenced is not None
    return Next(row=to(row, "fenced", replace(d, fenced=replace(d.fenced, hold=False)), due=fx(f).wait_quiet))


# ── пары нет ─────────────────────────────────────────────────────────────────
def _barred(x: LeadFacts, d: LeadData) -> bool:
    return d.fenced is not None or any(w in QUORUM_WHY for w in x.jrn.fence)


def g_orphan(row: Row, ev: Event, f: object) -> bool:
    x = fx(f).base
    return not x.guest and not x.paired and _barred(x, data(row))


def g_orphan_tick(row: Row, ev: Event, f: object) -> bool:
    return step_is(ev, "unfence_unpaired") and g_orphan(row, ev, f)


def orphan(row: Row, ev: Event, f: object) -> Next:
    state = "off" if row.state == "fenced" else row.state
    return Next(row=to(row, state, replace(data(row), fenced=None)), role="holder", role_why="unfence_unpaired")


def unpair(row: Row, ev: Event, f: object) -> Next:
    x = fx(f).base
    new = to(row, "off", LeadData())
    if not x.guest and _barred(x, data(row)):
        return Next(row=new, role="holder", role_why="unfence_unpaired")
    return Next(row=new)


__all__ = ["armed", "back", "disarmed", "first_tick", "g_armed", "g_back", "g_disarmed", "g_due", "g_first_tick",
           "g_guest_start", "g_hook", "g_long", "g_lost", "g_members", "g_off", "g_orphan", "g_orphan_tick",
           "g_stale", "g_start", "guest_start", "lost", "members_in", "off", "orphan", "stale", "start", "tell",
           "unarmed", "unpair"]
