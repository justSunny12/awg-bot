"""cand_take.py — итоги переходов автомата `quorum_cand` и их охраны: решение «забираю» (запись, повторы круга,
ответы шлюзов основы, просьба лидеру и её сроки), снятие решения, причина запрета автоматического переезда и эпизод
«запись вручную». Общие части и состав её линии — `cand_moves.py`.

Решение пишется первым подтверждением машины кандидата и переживает перезапуск строкой: машина живёт в памяти
процесса, и решение, которого в ней уже нет, снимает сверка такта. Снятое решение возвращает эпоху шлюзам основы
словом `qrel` — всем, кому уходил `qtake`. Слова `qtake` шлёт сторона после записи на диск, по номеру сработавшей
строки; правило шлёт только `qrel` и просьбу лидеру — словами одной попытки (`once`): шлюз без гостевого канала и
упавшая сессия пары не держат за собой следующие слова автомата (обязательство шлюза без `qrel` кончается его сроком,
эпоху лидеру возвращает его `qstate`; просьбу без ответа сменяют точки по сроку `ask_s`).

Решение держится (`kept`), когда процесс открытия уже запущен, аварийный код введён либо приём идёт: его закрывает
только исход приёма. Решение, которое ждёт паузу автоматического переезда (`paused`), машина кандидата не ведёт:
«в машине его нет» к нему не относится — его снимают свои правила (`cand_code.py`).

Снятие решения шагом машины и вернувшимся своим взглядом закрывает и окно аварийного кода, открытое по голосам:
«нет» ушло — код не нужен. Перезапуск и потеря машины окно не трогают: его ведут правила окна по голосам.
"""
from __future__ import annotations

from dataclasses import replace
from typing import Final, Iterable

from awgbot.agent.quorum.model import Confirm, Rel, Take
from awgbot.agent.reserve.fsm.table import Effect, Emit, Event, GwSay, Next, PairSay, Row
from awgbot.agent.reserve.fsm.views import Taking
from awgbot.agent.reserve.move.table_model import EPH_WAIT_S, PKG_WAIT_S
from awgbot.agent.reserve.quorum import cand_moves as m
from awgbot.agent.reserve.quorum import cand_win as w
from awgbot.agent.reserve.quorum.cand_model import ASK_BUSY_MAX, CandData, CandFacts, Manual, TakeReply, Took
from awgbot.agent.wire.pair.words import Ask, AskNo
from awgbot.agent.wire.quorum.nodes import parse_node
from awgbot.agent.wire.quorum.words import QRel
from awgbot.proto.types import Moment

TAKE_BLOCKED: Final = "evt_reserveQuorum_take_blocked"
HOSTED: Final = ("serving", "releasing")


# ── общие части ──────────────────────────────────────────────────────────────
def free(x: CandFacts) -> bool:
    """Решение можно принять: приём сейчас начался бы, свой голосующий о её линии есть, приёма нет."""
    return x.block is None and x.own_e is not None and x.inn.state == "idle"


def kept(d: CandData, x: CandFacts) -> bool:
    """Решение держится: открытие запущено, код введён (исход процесса впереди) либо приём уже идёт — закрывает
    его только исход приёма."""
    return (d.taking is not None and d.taking.stage == "opened") or d.code.pending or x.inn.state != "idle"


def stage(d: CandData, name: str) -> bool:
    return d.taking is not None and d.taking.stage == name


def _taking(d: CandData) -> Taking:
    assert d.taking is not None
    return d.taking


def slot_of(node: str) -> int:
    """Слот узла-шлюза; сервер и имя не по форме — 0: слова ему нет."""
    try:
        return parse_node(node)[1]
    except ValueError:
        return 0


def _dropped(d: CandData) -> CandData:
    # номера точек — тоже часть решения: следующему решению они не годятся
    return replace(d, taking=None, took=None, stage_at=None, need_at=None, agreed_at=None, no_since=None,
                   asked=False, own_uns=False, points=())


def released(row: Row, x: CandFacts, extra: Iterable[str] = (), *, shut: Moment | None = None) -> Next:
    """Снять решение: `qrel` каждому шлюзу, кому уходил `qtake` (и названным шагом машины), по возрастанию имени;
    обязательства не записаны — слов нет. `shut` — момент снятия, когда вместе с решением уходит и «нет»: окно
    кода, открытое по голосам, закрывается; не назван — окно не трогается."""
    d = m.data(row)
    effects: tuple[Effect, ...] = ()
    if d.took is not None:
        word = QRel(l=d.took.l, e=d.took.e)
        slots = [slot_of(node) for node in sorted({*d.took.nodes, *extra})]
        effects = tuple(GwSay(slot, word, mine=False, once=True) for slot in slots if slot)
    new = _dropped(d)
    emits: tuple[Emit, ...] = ()
    if shut is not None and d.code.open and d.code.by == "quorum":
        win, emits = w.closed(d, x, shut, "quorum")
        new = replace(new, code=win)
    return Next(row=m.to(row, new), effects=effects, emits=emits)


def _ask(d: CandData, now: Moment) -> PairSay:
    """Просьба лидеру: с какого момента его не видят; вид переезда — по своему взгляду на момент решения."""
    return PairSay(Ask(since=d.no_since or now, kind="dead" if d.own_uns else "rf"), once=True)


def _points(d: CandData, now: Moment) -> CandData:
    return replace(d, taking=replace(_taking(d), stage="points"), stage_at=now, agreed_at=None)


# ── такт машины кандидата ────────────────────────────────────────────────────
def g_rel(row: Row, ev: Event, f: object) -> bool:
    t, d = m.tick(ev), m.data(row)
    return t is not None and isinstance(t.step, Rel) and d.taking is not None and not kept(d, m.fx(f).base)


def rel(row: Row, ev: Event, f: object) -> Next:
    t = m.tick(ev)
    assert t is not None and isinstance(t.step, Rel)
    return released(row, m.fx(f).base, t.step.nodes, shut=m.fx(f).now)


def confirm_of(ev: Event) -> Confirm | None:
    t = m.tick(ev)
    return t.step if t is not None and isinstance(t.step, Confirm) else None


def g_decide(row: Row, ev: Event, f: object) -> bool:
    x = m.fx(f).base
    return confirm_of(ev) is not None and m.data(row).taking is None and free(x) and x.side is not None


def decide(row: Row, ev: Event, f: object) -> Next:
    """Первое подтверждение машины: решение и обязательства шлюзов — в строку раньше слов `qtake`. Эпоха решения —
    эпоха своего голосующего в этот миг: повторы круга идут под ней же."""
    s, d, t, step = m.fx(f), m.data(row), m.tick(ev), confirm_of(ev)
    x = s.base
    assert t is not None and step is not None and x.own_e is not None and x.side is not None
    taking = Taking(e=x.own_e, nodes=step.nodes, stage="confirm", paused=False, busy=0, ok=(), n=step.n)
    return m.stay(row, replace(d, taking=taking, took=Took(l=x.side, e=x.own_e, nodes=step.nodes), stage_at=s.now,
                               no_since=t.no_since or s.now, own_uns=x.own == "uns", auto_block=None))


def g_again(row: Row, ev: Event, f: object) -> bool:
    return confirm_of(ev) is not None and stage(m.data(row), "confirm")


def again(row: Row, ev: Event, f: object) -> Next:
    """Повтор круга: новый номер и узлы, которым `qtake` ещё не уходил, — им тоже пойдёт `qrel`."""
    d, step = m.data(row), confirm_of(ev)
    assert step is not None
    was = _taking(d)
    nodes = was.nodes + tuple(n for n in step.nodes if n not in was.nodes)
    took = replace(d.took, nodes=d.took.nodes + tuple(n for n in step.nodes if n not in d.took.nodes)) \
        if d.took is not None else None
    return m.stay(row, replace(d, taking=replace(was, n=step.n, nodes=nodes), took=took))


def g_manual(row: Row, ev: Event, f: object) -> bool:
    d = m.data(row)
    return (confirm_of(ev) is not None and d.taking is None and m.fx(f).base.block == "manual_dns"
            and (d.manual is None or not d.manual.told))


def manual(row: Row, ev: Event, f: object) -> Next:
    """Запись вручную: переезд сюда сам не пойдёт — сказать один раз за эпизод."""
    s, d, t = m.fx(f), m.data(row), m.tick(ev)
    x = s.base
    assert t is not None
    since = t.no_since or s.now
    said = m.emit(TAKE_BLOCKED, "manual_dns", peer=x.peer, me=m.me_name(x), since=since, no=len(t.tally.no),
                  voters=x.v, linked=x.session_up)
    return Next(row=m.to(row, replace(d, auto_block="manual_dns", manual=Manual(told=True, since=since))),
                emits=(said,))


def g_blocked(row: Row, ev: Event, f: object) -> bool:
    x, d = m.fx(f).base, m.data(row)
    return confirm_of(ev) is not None and d.taking is None and x.block is not None and x.block != d.auto_block


def blocked(row: Row, ev: Event, f: object) -> Next:
    return m.stay(row, replace(m.data(row), auto_block=m.fx(f).base.block))


def g_take(row: Row, ev: Event, f: object) -> bool:
    t = m.tick(ev)
    return t is not None and isinstance(t.step, Take) and stage(m.data(row), "confirm")


def take(row: Row, ev: Event, f: object) -> Next:
    """Подтверждений хватило: лидер на связи — просьба ему (переезд по её ключу), иначе сразу точки ключа кворума."""
    s, d, t = m.fx(f), m.data(row), m.tick(ev)
    assert t is not None and isinstance(t.step, Take)
    was = replace(_taking(d), ok=t.step.nodes)
    if s.base.peer_alive:
        return Next(row=m.to(row, replace(d, taking=replace(was, stage="ask"), stage_at=s.now, asked=True)),
                    effects=(_ask(d, s.now),))
    return m.stay(row, replace(d, taking=replace(was, stage="points"), stage_at=s.now, asked=False))


def _settle(row: Row, ev: Event, f: object) -> bool:
    """Сверка без шага при решении, которое ещё можно снять."""
    t, d = m.tick(ev), m.data(row)
    return t is not None and t.step is None and d.taking is not None and not kept(d, m.fx(f).base)


def g_lost(row: Row, ev: Event, f: object) -> bool:
    """В строке решение есть, а в машине его нет: процесс перезапущен либо машина создана заново."""
    t = m.tick(ev)
    return (_settle(row, ev, f) and t is not None and not t.confirming and not t.decided
            and not _taking(m.data(row)).paused)


def g_own_back(row: Row, ev: Event, f: object) -> bool:
    """Решали при своём «не вижу», а свой взгляд вернулся: её бот жив."""
    return _settle(row, ev, f) and m.data(row).own_uns and m.fx(f).base.own in ("see", "held")


def drop(row: Row, ev: Event, f: object) -> Next:
    return released(row, m.fx(f).base)


def own_back(row: Row, ev: Event, f: object) -> Next:
    return released(row, m.fx(f).base, shut=m.fx(f).now)


def g_manual_over(row: Row, ev: Event, f: object) -> bool:
    t = m.tick(ev)
    return (t is not None and t.step is None and m.data(row).manual is not None and bool(t.tally.yes)
            and t.no_since is None)


def manual_over(row: Row, ev: Event, f: object) -> Next:
    return m.stay(row, replace(m.data(row), manual=None))


# ── ответы шлюзов основы на «забираю» ────────────────────────────────────────
def _reply(row: Row, ev: Event) -> TakeReply | None:
    d, r = m.data(row), ev.body
    if not isinstance(r, TakeReply) or not stage(d, "confirm") or r.e != _taking(d).e:
        return None
    return r


def g_take_ok(row: Row, ev: Event, f: object) -> bool:
    r = _reply(row, ev)
    return r is not None and r.node in _taking(m.data(row)).nodes and r.node not in _taking(m.data(row)).ok


def take_ok(row: Row, ev: Event, f: object) -> Next:
    d = m.data(row)
    assert isinstance(ev.body, TakeReply)
    return m.stay(row, replace(d, taking=replace(_taking(d), ok=_taking(d).ok + (ev.body.node,))))


def g_take_no(row: Row, ev: Event, f: object) -> bool:
    r = _reply(row, ev)
    return r is not None and r.node in _taking(m.data(row)).ok


def take_no(row: Row, ev: Event, f: object) -> Next:
    """Отказавший из подтвердивших уходит; из тех, кому ушёл `qtake`, — нет: ему ещё пойдёт `qrel`."""
    d = m.data(row)
    assert isinstance(ev.body, TakeReply)
    left = tuple(n for n in _taking(d).ok if n != ev.body.node)
    return m.stay(row, replace(d, taking=replace(_taking(d), ok=left)))


# ── отказ лидера на просьбу ──────────────────────────────────────────────────
def g_ask_no(reason: str) -> m.Guard:
    def guard(row: Row, ev: Event, f: object) -> bool:
        return isinstance(ev.body, AskNo) and ev.body.reason == reason and stage(m.data(row), "ask")
    return guard


def ask_busy(row: Row, ev: Event, f: object) -> Next:
    """Лидер занят ходом: счёт отказов и новый срок ожидания — просьбу повторит сверка такта."""
    d = m.data(row)
    return m.stay(row, replace(d, taking=replace(_taking(d), busy=_taking(d).busy + 1), stage_at=m.fx(f).now))


def ask_quorum(row: Row, ev: Event, f: object) -> Next:
    """У лидера большинство «да» — ответ окончательный: дальше точки ключа кворума."""
    return m.stay(row, _points(m.data(row), m.fx(f).now))


# ── исход приёма ─────────────────────────────────────────────────────────────
def g_bound(row: Row, ev: Event, f: object) -> bool:
    d = m.data(row)
    return d.taking is not None or d.took is not None


def served(row: Row, ev: Event, f: object) -> Next:
    """Приём состоялся: эпоха e + 1 у шлюзов верна — `qrel` не идёт; причина запрета и эпизод «запись вручную»
    кончились вместе с решением."""
    return m.stay(row, replace(_dropped(m.data(row)), auto_block=None, manual=None))


def g_hosted(row: Row, ev: Event, f: object) -> bool:
    """Приём состоялся, а события о нём строка не видела (перезапуск между фиксациями)."""
    return m.refresh(ev) and m.fx(f).base.inn.state in HOSTED and g_bound(row, ev, f)


# ── сверка такта `reserve.quorum` ────────────────────────────────────────────
def g_no_machine(row: Row, ev: Event, f: object) -> bool:
    x, d = m.fx(f).base, m.data(row)
    return m.refresh(ev) and d.taking is not None and not kept(d, x) and not x.exists


def _asking(row: Row, ev: Event, f: object) -> bool:
    return m.refresh(ev) and m.fx(f).base.inn.state == "idle" and stage(m.data(row), "ask")


def g_agreed(row: Row, ev: Event, f: object) -> bool:
    d = m.data(row)
    return _asking(row, ev, f) and d.asked and m.fx(f).base.peer_leaving and d.agreed_at is None


def agreed(row: Row, ev: Event, f: object) -> Next:
    """Лидер согласился и отдаёт пользователей сам: срок ответа на просьбу больше не идёт."""
    return m.stay(row, replace(m.data(row), agreed_at=m.fx(f).now))


def g_agreed_over(row: Row, ev: Event, f: object) -> bool:
    s, d = m.fx(f), m.data(row)
    return (_asking(row, ev, f) and d.agreed_at is not None
            and (not s.base.peer_leaving or m.secs(s.now, d.agreed_at) >= PKG_WAIT_S + EPH_WAIT_S))


def to_points(row: Row, ev: Event, f: object) -> Next:
    return m.stay(row, _points(m.data(row), m.fx(f).now))


def g_ask_due(row: Row, ev: Event, f: object) -> bool:
    s, d = m.fx(f), m.data(row)
    return (_asking(row, ev, f) and d.agreed_at is None and d.stage_at is not None
            and m.secs(s.now, d.stage_at) >= s.base.ask_s)


def ask_due(row: Row, ev: Event, f: object) -> Next:
    """Срок ответа вышел. Лидер отвечал «занят» и на связи — просьба повторяется (счёт растёт только его словом);
    иначе — точки ключа кворума."""
    s, d = m.fx(f), m.data(row)
    if 0 < _taking(d).busy < ASK_BUSY_MAX and s.base.peer_alive:
        return Next(row=m.to(row, replace(d, stage_at=s.now)), effects=(_ask(d, s.now),))
    return m.stay(row, replace(d, taking=replace(_taking(d), stage="points"), stage_at=s.now))


def g_block_moved(row: Row, ev: Event, f: object) -> bool:
    x, d = m.fx(f).base, m.data(row)
    return m.refresh(ev) and d.auto_block is not None and d.taking is None and x.block != d.auto_block


__all__ = ["HOSTED", "TAKE_BLOCKED", "again", "agreed", "ask_busy", "ask_due", "ask_quorum", "blocked", "confirm_of",
           "decide", "drop", "free", "g_again", "g_agreed", "g_agreed_over", "g_ask_due", "g_ask_no", "g_block_moved",
           "g_blocked", "g_bound", "g_decide", "g_hosted", "g_lost", "g_manual", "g_manual_over", "g_no_machine",
           "g_own_back", "g_rel", "g_take", "g_take_no", "g_take_ok", "kept", "manual", "manual_over", "own_back",
           "rel", "released", "served", "slot_of", "stage", "take", "take_no", "take_ok", "to_points"]
