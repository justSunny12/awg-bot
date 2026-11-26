"""cand_code.py — итоги переходов автомата `quorum_cand` и их охраны: окно аварийного кода. Решение «на паузе»,
открытие и закрытие окна по голосам, запасной сигнал по линку, ввод кода и исход процесса открытия по коду.
Предусловия и события окна — `cand_win.py`; решение «забираю» и его снятие — `cand_take.py`.

Решение «на паузе»: автоматическому переезду мешает только пауза (после отказа открытия либо между переездами), а
сам я её не вижу — решение пишется сразу в стадии кода и ждёт: пауза кончилась — идёт обычным путём, большинство
«нет» ушло — снимается. Окно при этом открыто: код паузу обходит.

Вне решения окно следует голосам раз в такт: сам не вижу, никто не видит, большинства «нет» нет — открыто; кто-то
видит либо «нет» набрало большинство — закрыто. Окно по линку голосам не подчиняется: его ведёт свой шаг такта, пока
кворум её линии не решает; кворум вернулся, а я её не вижу — окно переходит под правила голосов.

Ввод кода закрывает окно ДО запуска процесса и ставит отметку «код введён» (`pending`): пока она стоит, решение
держится. Событие ввода кода приходит автомату мимо стороны, поэтому слово `qtake{how: code}` шлюзам решения ставит
сам переход — действиями одной попытки. `qrel` срыва своё «забираю» не обгоняет: он встаёт в ту же очередь следом, а
срыв раньше такта движка ждущее слово снимает (переход со сменой состояния строки снимает ждущие действия) — шлюзу,
который эпохи не поднимал, отбой безвреден.
Отказ процесса окно снова открывает; «код не подошёл» — попытка в счёт.
"""
from __future__ import annotations

from dataclasses import replace
from typing import Final

from awgbot.agent.reserve.fsm.table import Effect, Event, GwSay, Next, Row
from awgbot.agent.reserve.fsm.views import Taking
from awgbot.agent.reserve.model import CODE_WRONG
from awgbot.agent.reserve.quorum import cand_moves as m
from awgbot.agent.reserve.quorum import cand_take as tk
from awgbot.agent.reserve.quorum import cand_win as w
from awgbot.agent.reserve.quorum.cand_model import (CODE_TRIES, CandData, CandTick, CodeClosed, CodeTaken, InFailed,
                                                    Took)
from awgbot.agent.reserve.quorum.model import QuoTick
from awgbot.agent.wire.quorum.nodes import Side
from awgbot.agent.wire.quorum.words import QTake

PAUSES: Final = ("damper", "interval")
SEEN: Final = ("see", "held")


def _settle(ev: Event) -> CandTick | None:
    """Сверка такта машины без шага."""
    t = m.tick(ev)
    return t if t is not None and t.step is None else None


def _paused(d: CandData) -> bool:
    return d.taking is not None and d.taking.stage == "code" and d.taking.paused


def _shut(row: Row, f: object, why: CodeClosed, quiet: bool = False) -> Next:
    s, d = m.fx(f), m.data(row)
    win, emits = w.closed(d, s.base, s.now, why, quiet=quiet)
    return Next(row=m.to(row, replace(d, code=win)), emits=emits)


# ── решение «на паузе» ───────────────────────────────────────────────────────
def g_pause(row: Row, ev: Event, f: object) -> bool:
    x = m.fx(f).base
    return (tk.confirm_of(ev) is not None and m.data(row).taking is None and x.block in PAUSES and x.own == "uns"
            and w.code_ok(x) and x.own_e is not None and w.zone_free(x))


def pause(row: Row, ev: Event, f: object) -> Next:
    """Мешает только пауза автоматического переезда: решение ждёт в стадии кода, `qtake` никому не идёт."""
    s, d, t = m.fx(f), m.data(row), m.tick(ev)
    x = s.base
    assert t is not None and x.own_e is not None
    no_since = t.no_since or s.now
    new = replace(d, taking=Taking(e=x.own_e, nodes=(), stage="code", paused=True, busy=0), stage_at=s.now,
                  no_since=no_since, own_uns=True, auto_block=x.block)
    if not w.can_open(d, x):
        return m.stay(row, new)
    win, emits = w.opened(d, x, s.now, by="quorum", since=x.own_since or no_since, n=len(t.tally.no), v=x.v)
    return Next(row=m.to(row, replace(new, code=win)), emits=emits)


def g_resume(row: Row, ev: Event, f: object) -> bool:
    x, d = m.fx(f).base, m.data(row)
    return (tk.confirm_of(ev) is not None and _paused(d) and tk.free(x) and x.side is not None
            and not d.code.pending)


def resume(row: Row, ev: Event, f: object) -> Next:
    """Пауза кончилась: решение идёт обычным путём под эпохой своего голосующего в этот миг (за паузу она могла
    подняться); начало большинства «нет» — прежнее, окно не трогается."""
    s, d, step = m.fx(f), m.data(row), tk.confirm_of(ev)
    x = s.base
    assert step is not None and x.own_e is not None and x.side is not None
    taking = Taking(e=x.own_e, nodes=step.nodes, stage="confirm", paused=False, busy=0, ok=(), n=step.n)
    return m.stay(row, replace(d, taking=taking, took=Took(l=x.side, e=x.own_e, nodes=step.nodes), stage_at=s.now,
                               own_uns=x.own == "uns", auto_block=None))


def g_alone(row: Row, ev: Event, f: object) -> bool:
    """Один голосующий не решает."""
    x, d = m.fx(f).base, m.data(row)
    return _settle(ev) is not None and d.taking is not None and not tk.kept(d, x) and x.v < 2


def g_pause_over(row: Row, ev: Event, f: object) -> bool:
    """Большинство «нет» ушло, пока решение ждало паузу."""
    t, x, d = _settle(ev), m.fx(f).base, m.data(row)
    return t is not None and _paused(d) and not tk.kept(d, x) and not w.maj(t, x)


# ── окно по голосам ──────────────────────────────────────────────────────────
def g_votes_shut(row: Row, ev: Event, f: object) -> bool:
    t, x, d = _settle(ev), m.fx(f).base, m.data(row)
    return (t is not None and d.code.open and d.code.by == "quorum" and d.taking is None and not w.tie_told(d)
            and not w.want(t, x) and (w.maj(t, x) or bool(t.tally.yes)))


def votes_shut(row: Row, ev: Event, f: object) -> Next:
    t, x = _settle(ev), m.fx(f).base
    assert t is not None
    return _shut(row, f, "taken" if w.maj(t, x) else "seen" if x.v < 2 else "quorum")


def g_votes_open(row: Row, ev: Event, f: object) -> bool:
    t, x, d = _settle(ev), m.fx(f).base, m.data(row)
    return (t is not None and d.taking is None and not w.tie_told(d) and w.want(t, x) and w.can_open(d, x)
            and w.code_ok(x))


def votes_open(row: Row, ev: Event, f: object) -> Next:
    s, d, t = m.fx(f), m.data(row), _settle(ev)
    x = s.base
    assert t is not None
    win, emits = w.opened(d, x, s.now, by="quorum", since=x.own_since or s.now, n=len(t.tally.no), v=x.v)
    return Next(row=m.to(row, replace(d, code=win)), emits=emits)


# ── сверка такта `reserve.quorum` ────────────────────────────────────────────
def g_hosting(row: Row, ev: Event, f: object) -> bool:
    return m.refresh(ev) and m.data(row).code.open and not w.zone_free(m.fx(f).base)


def hosting(row: Row, ev: Event, f: object) -> Next:
    """Приём идёт: коду уже нечего открывать. Сказать — только о переезде, который начался сам; начатый кнопкой или
    кодом человек видел."""
    return _shut(row, f, "taken", quiet=m.fx(f).base.inn.kind not in ("dead", "rf"))


def g_pending_served(row: Row, ev: Event, f: object) -> bool:
    return m.refresh(ev) and m.data(row).code.pending and m.fx(f).base.inn.state in tk.HOSTED


def pending_served(row: Row, ev: Event, f: object) -> Next:
    d = m.data(row)
    return m.stay(row, replace(d, code=replace(d.code, pending=False)))


def g_not_started(row: Row, ev: Event, f: object) -> bool:
    """Код введён, а процесс открытия не идёт: приём по коду не пошёл."""
    return m.refresh(ev) and m.data(row).code.pending and w.zone_free(m.fx(f).base)


# ── ввод кода и исход процесса по коду ───────────────────────────────────────
def g_code_in(row: Row, ev: Event, f: object) -> bool:
    d = m.data(row)
    return (isinstance(ev.body, CodeTaken) and d.code.open
            and len(w.live(d.code.tries, m.fx(f).now)) < CODE_TRIES)


def _code_says(taking: Taking, side: Side | None) -> tuple[Effect, ...]:
    """«Забираю» по коду каждому шлюзу записанного решения, по возрастанию имени узла: без условий и ответа, круга
    нет. Одной попыткой: шлюз без канала очередь не держит. Узлов либо линии нет — слов нет."""
    if side is None:
        return ()
    word = QTake(l=side, e=taking.e, n=0, how="code")
    slots = [tk.slot_of(node) for node in sorted(taking.nodes)]
    return tuple(GwSay(slot, word, mine=False, once=True) for slot in slots if slot)


def code_in(row: Row, ev: Event, f: object) -> Next:
    """Код принят к открытию: окно закрыто до запуска процесса. Путь по коду несёт своё «забираю»: решение со стадией
    кода и шлюзы основы с живым каналом — им этим же переходом идёт `qtake{how: code}`, срыв вернёт им эпоху словом
    `qrel` следующим действием той же очереди."""
    s, d = m.fx(f), m.data(row)
    x = s.base
    win = replace(d.code, open=False, closed="used", closed_at=s.now, pending=True, tries=w.live(d.code.tries, s.now))
    known = d.taking is not None or x.own_e is not None
    taking = replace(d.taking, stage="code") if d.taking is not None \
        else Taking(e=x.own_e or 0, nodes=(), stage="code", paused=False, busy=0)
    if not taking.nodes and known and x.side is not None:
        taking = replace(taking, nodes=x.gw_live)
    took = d.took
    if took is None and taking.nodes and x.side is not None:
        took = Took(l=x.side, e=taking.e, nodes=taking.nodes)
    new = replace(d, code=win, taking=taking, took=took, stage_at=s.now, moved_by="code")
    return Next(row=m.to(row, new), effects=_code_says(taking, x.side))


def g_pending(row: Row, ev: Event, f: object) -> bool:
    return m.data(row).code.pending


def _reopened(row: Row, f: object) -> tuple[Next, CandData]:
    """Приём по коду не состоялся: решение снято (`qrel` тем, кому сказано «забираю»), окно снова открыто."""
    s, d = m.fx(f), m.data(row)
    nxt = tk.released(row, s.base)
    win = replace(d.code, open=True, pending=False, closed=None, closed_at=None, tries=w.live(d.code.tries, s.now))
    return nxt, replace(m.data(nxt.row), code=win)


def reopen(row: Row, ev: Event, f: object) -> Next:
    nxt, new = _reopened(row, f)
    return replace(nxt, row=m.to(row, new))


def g_code_failed(row: Row, ev: Event, f: object) -> bool:
    return isinstance(ev.body, InFailed) and m.data(row).code.pending


def code_failed(row: Row, ev: Event, f: object) -> Next:
    """Процесс по коду отказал: «код не подошёл» — попытка в счёт; иной отказ попытку не тратит."""
    s, b = m.fx(f), ev.body
    x = s.base
    assert isinstance(b, InFailed)
    nxt, new = _reopened(row, f)
    if b.fail in CODE_WRONG:
        new = replace(new, code=replace(new.code, tries=new.code.tries + (s.now,)))
        said = m.emit(w.CODE_BAD, left=max(0, CODE_TRIES - len(new.code.tries)))
    else:
        said = m.emit(w.CODE_FAILED, peer=x.peer, reason=b.fail or b.why)
    return replace(nxt, row=m.to(row, new), emits=(said,) if x.peer_admin else ())


# ── запасной сигнал по линку ─────────────────────────────────────────────────
def _watch(ev: Event) -> bool:
    return isinstance(ev.body, QuoTick) and ev.body.step == "code_link_watch"


def _by_link(row: Row, ev: Event) -> bool:
    d = m.data(row)
    return _watch(ev) and d.code.open and d.code.by == "link"


def g_link_handed(row: Row, ev: Event, f: object) -> bool:
    x = m.fx(f).base
    return _by_link(row, ev) and w.normal(x) and x.own == "uns"


def link_handed(row: Row, ev: Event, f: object) -> Next:
    """Кворум её линии вернулся, а я её не вижу: окно остаётся и дальше следует голосам."""
    d = m.data(row)
    return m.stay(row, replace(d, code=replace(d.code, by="quorum")))


def g_link_seen(row: Row, ev: Event, f: object) -> bool:
    x = m.fx(f).base
    return _by_link(row, ev) and w.normal(x) and x.own in SEEN


def link_seen(row: Row, ev: Event, f: object) -> Next:
    return _shut(row, f, "seen")


def g_link_quiet(row: Row, ev: Event, f: object) -> bool:
    """Свой взгляд ещё не сложился: пока он новый, а она не на связи, окно ждёт."""
    x = m.fx(f).base
    return (_by_link(row, ev) and w.normal(x) and x.own not in ("uns", *SEEN)
            and not (x.own == "new" and not x.peer_alive))


def link_quiet(row: Row, ev: Event, f: object) -> Next:
    return _shut(row, f, "link", quiet=True)


def g_link_open(row: Row, ev: Event, f: object) -> bool:
    s, d = m.fx(f), m.data(row)
    x = s.base
    return (_watch(ev) and not w.normal(x) and not x.peer_alive and not (x.blind and x.gw_sees)
            and w.can_open(d, x) and w.link_ok(x) and x.down_since is not None
            and m.secs(s.now, x.down_since) >= w.up_s(x))


def link_open(row: Row, ev: Event, f: object) -> Next:
    """Её кворум не решает, а она не на связи дольше срока «нет»: чисел у такого окна нет, только причина."""
    s, d = m.fx(f), m.data(row)
    x = s.base
    assert x.down_since is not None
    win, emits = w.opened(d, x, s.now, by="link", since=x.down_since, n=0, v=0, off=w.link_off(x))
    return Next(row=m.to(row, replace(d, code=win)), emits=emits)


def g_link_back(row: Row, ev: Event, f: object) -> bool:
    x = m.fx(f).base
    return _by_link(row, ev) and not w.normal(x) and (x.peer_alive or (x.blind and x.gw_sees))


def link_back(row: Row, ev: Event, f: object) -> Next:
    return _shut(row, f, "link" if m.fx(f).base.peer_alive else "quorum")


__all__ = ["code_failed", "code_in", "g_alone", "g_code_failed", "g_code_in", "g_hosting", "g_link_back",
           "g_link_handed", "g_link_open", "g_link_quiet", "g_link_seen", "g_not_started", "g_pause", "g_pause_over",
           "g_pending", "g_pending_served", "g_resume", "g_votes_open", "g_votes_shut", "hosting", "link_back",
           "link_handed", "link_open", "link_quiet", "link_seen", "pause", "pending_served", "reopen", "resume",
           "votes_open", "votes_shut"]
