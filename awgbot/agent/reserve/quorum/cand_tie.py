"""cand_tie.py — итоги переходов автомата `quorum_cand`: ничья о линии второй стороны и тихое окно аварийного кода на
её время. Чистые функции над строкой, событием и снимком перехода.

Ничью складывает машина кандидата; правилам она приходит фактом сверки (`CandTick.tie`, `tie_since`), а сроки считают
правила: до объявления — от момента, с которого ничья сложена (не сказанная ничья в строке не лежит), отбой — от
отметки `CandTie.over` (её ставит сверка, первой увидевшая, что ничьей нет). Сказанная отметка переживает перезапуск:
длящаяся ничья второй раз не объявляется. Пока приём идёт, нет ни объявления, ни отбоя «остались» — исход ещё не
известен; «переехали» говорит сверка такта `reserve.quorum` по состоявшемуся приёму записанным счётом: машины
кандидата к этому моменту уже нет.

Тихое окно: объявление открывает окно кода без запроса кода (о коде говорит само событие ничьей) — только при своём
«не вижу»; предусловия кода при этом не сверяются. Отбой закрывает только окно ничьей и только когда решения нет:
окна кворума и линка ведут свои правила.
"""
from __future__ import annotations

from dataclasses import replace
from typing import Final, Mapping, Sequence

from awgbot.agent.quorum.model import Timing
from awgbot.agent.reserve.fsm.table import Event, Next, Row
from awgbot.agent.reserve.quorum import cand_moves as m
from awgbot.agent.reserve.quorum import cand_win as w
from awgbot.agent.reserve.quorum.cand_model import CandData, CandFacts, CandTick, CandTie, CodeWin
from awgbot.agent.reserve.quorum.cand_take import HOSTED
from awgbot.agent.wire.quorum.nodes import Node
from awgbot.agent.wire.quorum.probe import ProbeInfo
from awgbot.proto.types import Moment

TIE: Final = "evt_reserveQuorum_tie"
TIE_OVER: Final = "evt_reserveQuorum_tie_over"


# ── сроки и помощники ────────────────────────────────────────────────────────
def tie_s(x: CandFacts) -> int:
    # цифр её лидера нет — сроки по умолчанию
    return (x.timing or Timing()).tie_s


def clear_s(x: CandFacts) -> int:
    return (x.timing or Timing()).tie_clear_s


def best(yes: Sequence[Node], infos: Mapping[Node, ProbeInfo]) -> tuple[ProbeInfo | None, Node | None]:
    """Справка о её трафике событию ничьей: самая поздняя из справок видящих узлов и чья она. Узел без справки и
    справка без момента снятия не идут; при равных моментах — первый по порядку `yes`; нет ни одной — `(None, None)`.
    Зовёт сторона, собирая тело такта."""
    found: ProbeInfo | None = None
    by: Node | None = None
    for node in yes:
        info = infos.get(node)
        if info is None or not info.at:
            continue
        if found is None or info.at > found.at:
            found, by = info, node
    return found, by


def quiet_open(d: CandData, now: Moment) -> CodeWin:
    """Тихое окно ничьей: эпизод прежнего окна продолжается (и помнится, сказано ли в нём); окна не было — эпизод с
    этого момента, не сказано."""
    return replace(d.code, open=True, since=now, by="tie", closed=None, closed_at=None, pending=False,
                   tries=w.live(d.code.tries, now), episode=d.code.episode or now,
                   told=d.code.told if d.code.episode else False)


def _settle(ev: Event) -> CandTick | None:
    """Сверка такта машины без шага: строки ничьей срабатывают только ею."""
    t = m.tick(ev)
    return t if t is not None and t.step is None else None


def _mark(row: Row, ev: Event, *, tie: bool) -> CandTie | None:
    """Сказанная отметка при сверке с названным значением `tie`; сверки или сказанной ничьей нет — `None`."""
    t, got = _settle(ev), m.data(row).tie
    return got if t is not None and t.tie == tie and got is not None and got.told else None


def _own_window(d: CandData) -> bool:
    """Открыто окно ничьей, и решения нет: под решением окно ведут правила решения."""
    return d.code.open and d.code.by == "tie" and d.taking is None


# ── объявление ───────────────────────────────────────────────────────────────
def g_tell(row: Row, ev: Event, f: object) -> bool:
    s, d, t = m.fx(f), m.data(row), _settle(ev)
    return (t is not None and t.tie and t.tie_since is not None and not w.tie_told(d)
            and m.secs(s.now, t.tie_since) >= tie_s(s.base) and w.zone_free(s.base))


def tell(row: Row, ev: Event, f: object) -> Next:
    """Ничья сказана: кто видит и кто нет — по счёту машины; справка видящего узла — какая есть. Событие одно:
    дойдёт ли оно до администратора второго сервера, называет поле `peer_told`."""
    s, d, t = m.fx(f), m.data(row), _settle(ev)
    x = s.base
    assert t is not None and t.tie_since is not None
    info = t.info
    said = m.emit(TIE, "candidate", peer=x.peer, since=t.tie_since, see=list(t.tally.yes), no=list(t.tally.no),
                  peer_told=w.reach(x), online=info.hs if info is not None else None,
                  flow=info.flow if info is not None else None, info_at=info.at if info is not None else None,
                  info_by=t.info_by if info is not None else None)
    new = replace(d, tie=CandTie(since=t.tie_since, told=True, over=None, y=len(t.tally.yes), v=x.v))
    if x.own == "uns" and w.can_open(d, x):
        new = replace(new, code=quiet_open(d, s.now))
    return Next(row=m.to(row, new), emits=(said,))


def g_back(row: Row, ev: Event, f: object) -> bool:
    got = _mark(row, ev, tie=True)
    return got is not None and got.over is not None


def back(row: Row, ev: Event, f: object) -> Next:
    """Ничья вернулась в срок отбоя: объявление то же, срок отбоя снят."""
    d = m.data(row)
    assert d.tie is not None
    return m.stay(row, replace(d, tie=replace(d.tie, over=None)))


# ── отбой ────────────────────────────────────────────────────────────────────
def g_gone(row: Row, ev: Event, f: object) -> bool:
    got = _mark(row, ev, tie=False)
    return got is not None and got.over is None


def gone(row: Row, ev: Event, f: object) -> Next:
    d = m.data(row)
    assert d.tie is not None
    return m.stay(row, replace(d, tie=replace(d.tie, over=m.fx(f).now)))


def g_over(row: Row, ev: Event, f: object) -> bool:
    s, got = m.fx(f), _mark(row, ev, tie=False)
    return (got is not None and got.over is not None and m.secs(s.now, got.over) >= clear_s(s.base)
            and w.zone_free(s.base))


def over(row: Row, ev: Event, f: object) -> Next:
    """Ничьей нет весь срок отбоя, приёма нет: «остались» — счётом этой сверки."""
    s, d, t = m.fx(f), m.data(row), _settle(ev)
    x = s.base
    assert t is not None and d.tie is not None
    n = len(t.tally.yes)
    said = m.emit(TIE_OVER, "stayed", server=x.peer, yes=n, voters=x.v)
    new = replace(d, tie=replace(d.tie, told=False, over=s.now, y=n, v=x.v))
    if _own_window(d):
        new = replace(new, code=w.closed(d, x, s.now, "tie_over")[0])
    return Next(row=m.to(row, new), emits=(said,))


def g_stale(row: Row, ev: Event, f: object) -> bool:
    """Окно ничьей без сказанной ничьей и без решения: отбой застал решение, а оно потом снято, либо отказ процесса
    по коду снова открыл окно уже после отбоя."""
    d = m.data(row)
    return _settle(ev) is not None and _own_window(d) and not w.tie_told(d)


def stale(row: Row, ev: Event, f: object) -> Next:
    s, d = m.fx(f), m.data(row)
    return m.stay(row, replace(d, code=w.closed(d, s.base, s.now, "tie_over")[0]))


# ── счёт сказанной ничьей ────────────────────────────────────────────────────
def g_count(row: Row, ev: Event, f: object) -> bool:
    """Счёт сказанной ничьей сменился, зона свободна — запомнить: строка стоит последней в сверке."""
    x, t, got = m.fx(f).base, _settle(ev), m.data(row).tie
    return (t is not None and got is not None and got.told and w.zone_free(x)
            and (got.y, got.v) != (len(t.tally.yes), x.v))


def counted(row: Row, ev: Event, f: object) -> Next:
    x, d, t = m.fx(f).base, m.data(row), _settle(ev)
    assert d.tie is not None and t is not None
    return m.stay(row, replace(d, tie=replace(d.tie, y=len(t.tally.yes), v=x.v)))


# ── приём состоялся ──────────────────────────────────────────────────────────
def g_moved(row: Row, ev: Event, f: object) -> bool:
    """Её пользователи здесь: сказанная ничья кончилась переездом — отбой сейчас, а не сроком с исходом «остались»."""
    return m.refresh(ev) and w.tie_told(m.data(row)) and m.fx(f).base.inn.state in HOSTED


def moved(row: Row, ev: Event, f: object) -> Next:
    """Счёт — записанный последней сверкой до приёма; его нет — отметка закрыта без события. Окно кода не трогается:
    при идущем приёме его закрывает своё правило."""
    s, d = m.fx(f), m.data(row)
    assert d.tie is not None
    mark = replace(d.tie, told=False, over=s.now)
    if d.tie.y is None or d.tie.v is None:
        return m.stay(row, replace(d, tie=mark))
    said = m.emit(TIE_OVER, "moved", server=s.base.peer, yes=d.tie.y, voters=d.tie.v)
    return Next(row=m.to(row, replace(d, tie=mark)), emits=(said,))


__all__ = ["TIE", "TIE_OVER", "back", "best", "clear_s", "counted", "g_back", "g_count", "g_gone", "g_moved", "g_over",
           "g_stale", "g_tell", "gone", "moved", "over", "quiet_open", "stale", "tell", "tie_s"]
