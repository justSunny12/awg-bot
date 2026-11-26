"""cand_points.py — итоги переходов автомата `quorum_cand` и их охраны: точки ключа кворума. Просьба точки шлюзам
основы и её повтор, приём точек, запуск процесса открытия, уход к окну аварийного кода, когда точек не набралось.

В строке — только номера `x` принятых точек: сами точки и вход процесса держит сторона в памяти. Правило считает,
хватает ли точек (`enough`); сторона по нему кладёт вход процесса и лишь затем шлёт `take:input` — событие запуска
идёт автомату приёма той же транзакцией. Исхода запуска назад нет: процесс не пошёл — это видно следующей сверкой
по состоянию приёма.

Своя точка в счёт идёт только при своём «не вижу» сейчас: сервер, который сам видит её бот, своей долей ключ не
собирает. Слова `qneed` — одной попытки: шлюз без гостевого канала очередь не держит, просьбу повторяет срок.
"""
from __future__ import annotations

from dataclasses import replace

from awgbot.agent.reserve.fsm.table import Effect, Event, GwSay, Next, Row, Send
from awgbot.agent.reserve.pair.keys.model import GATEWAY_X0
from awgbot.agent.reserve.quorum import cand_moves as m
from awgbot.agent.reserve.quorum import cand_take as tk
from awgbot.agent.reserve.quorum import cand_win as w
from awgbot.agent.reserve.quorum.cand_model import NEED_RETRY_S, CandData, CandFacts, OpenReady, ShareIn
from awgbot.agent.reserve.take.model import QuorumOpen
from awgbot.agent.wire.quorum.words import QNeed
from awgbot.proto.types import Moment


def enough(d: CandData, x: CandFacts) -> bool:
    """Точек хватает на порог: ящик кворума есть, порог назван."""
    q = x.pq
    if q is None or not q.box or q.thr <= 0:
        return False
    own = 1 if x.own == "uns" and q.own else 0
    return len(d.points) + own >= q.thr


def needs(d: CandData, x: CandFacts, now: Moment) -> tuple[Effect, ...]:
    """Просьба точки каждому шлюзу, кому ушло «забираю»; ключей её линии у меня нет — просить нечем."""
    q = x.pq
    if q is None or not q.qf or x.side is None or d.taking is None:
        return ()
    word = QNeed(l=x.side, q_gen=q.q_gen, since=d.no_since or now, qf=q.qf)
    slots = [tk.slot_of(node) for node in d.taking.nodes]
    return tuple(GwSay(slot, word, mine=False, once=True) for slot in slots if slot)


def _collecting(row: Row, ev: Event, f: object) -> bool:
    return m.refresh(ev) and m.fx(f).base.inn.state == "idle" and tk.stage(m.data(row), "points")


def _due(row: Row, f: object) -> bool:
    s, d = m.fx(f), m.data(row)
    return d.need_at is not None and m.secs(s.now, d.need_at) >= 2 * NEED_RETRY_S


# ── просьба точки ────────────────────────────────────────────────────────────
def g_first(row: Row, ev: Event, f: object) -> bool:
    return _collecting(row, ev, f) and m.data(row).need_at is None


def g_again(row: Row, ev: Event, f: object) -> bool:
    return _collecting(row, ev, f) and _due(row, f)


def ask(row: Row, ev: Event, f: object) -> Next:
    """Срок идёт и без слов: без ключей её линии точек не будет, и дальше — окно кода."""
    s, d = m.fx(f), m.data(row)
    return Next(row=m.to(row, replace(d, need_at=s.now)), effects=needs(d, s.base, s.now))


def g_to_code(row: Row, ev: Event, f: object) -> bool:
    x = m.fx(f).base
    return _collecting(row, ev, f) and _due(row, f) and x.own == "uns" and w.can_open(m.data(row), x)


def to_code(row: Row, ev: Event, f: object) -> Next:
    """Точек не набралось, а сам я её не вижу: нужен код. Предусловия кода не сверяются — решение их уже прошло.
    В счёт «нет» — узлы решения и свой взгляд."""
    s, d = m.fx(f), m.data(row)
    x = s.base
    assert d.taking is not None
    win, emits = w.opened(d, x, s.now, by="quorum", since=x.own_since or d.no_since or s.now,
                          n=len(d.taking.nodes) + 1, v=x.v)
    taking = replace(d.taking, stage="code", paused=False)
    return Next(row=m.to(row, replace(d, taking=taking, stage_at=s.now, code=win)), emits=emits)


# ── приём точек и запуск открытия ────────────────────────────────────────────
def g_share(row: Row, ev: Event, f: object) -> bool:
    x, d, s = m.fx(f).base, m.data(row), ev.body
    return (isinstance(s, ShareIn) and tk.stage(d, "points") and x.pq is not None and s.q_gen == x.pq.q_gen
            and s.qf == x.pq.qf and s.x == s.slot + GATEWAY_X0 and s.x not in d.points)


def share(row: Row, ev: Event, f: object) -> Next:
    d = m.data(row)
    assert isinstance(ev.body, ShareIn)
    return m.stay(row, replace(d, points=d.points + (ev.body.x,)))


def g_launch(row: Row, ev: Event, f: object) -> bool:
    x, d = m.fx(f).base, m.data(row)
    return isinstance(ev.body, OpenReady) and tk.stage(d, "points") and enough(d, x) and x.inn.state == "idle"


def launch(row: Row, ev: Event, f: object) -> Next:
    """Процесс открытия запущен: с этого перехода решение закрывает только исход приёма."""
    s, d = m.fx(f), m.data(row)
    assert isinstance(ev.body, OpenReady) and d.taking is not None
    start = QuorumOpen(oid=ev.body.oid, kind="dead" if d.own_uns else "rf", at=s.now)
    new = replace(d, taking=replace(d.taking, stage="opened"), stage_at=s.now, moved_by="quorum")
    return Next(row=m.to(row, new), sends=(Send("in", Event("quorum:open", start)),))


def g_not_started(row: Row, ev: Event, f: object) -> bool:
    """Запуск был, а приём не идёт: открытие не пошло."""
    return m.refresh(ev) and tk.stage(m.data(row), "opened") and m.fx(f).base.inn.state == "idle"


__all__ = ["ask", "enough", "g_again", "g_first", "g_launch", "g_not_started", "g_share", "g_to_code", "launch",
           "needs", "share", "to_code"]
